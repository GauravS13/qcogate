"""Policy gate enforced in code. Every agent action passes through `check_action` before it runs.

The agent can only take the actions listed in AGENT_ACTIONS. Releasing a hold, marking a shipment
compliant and overriding a finding are HUMAN_ONLY and live behind a separate admin-token endpoint.
Document content can never choose recipients, URLs, tool names or permissions.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .db import Database

AGENT_ACTIONS = {"set_shipment_hold", "create_broker_task", "request_supplier_documents", "send_supplier_reminder"}
MAX_REMINDERS_PER_SHIPMENT = 1      # P-025: one reminder per document request, then stop and escalate
HUMAN_ONLY = {"release_hold", "mark_compliant", "override_finding", "reset_kill_switch"}
# Argument names that could redirect an action. The agent never supplies them; they come from master data.
FORBIDDEN_ARG_KEYS = {"to", "cc", "bcc", "recipient", "recipients", "email", "address", "url", "endpoint", "host"}


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    rule_id: str
    reason: str
    security_event: bool = False


def _deny(rule: str, reason: str, security: bool = False) -> PolicyDecision:
    return PolicyDecision(False, rule, reason, security)


def check_action(kind: str, payload: dict, *, db: Database, shipment_id: str | None, outcome: str | None,
                 domain_allowlist: tuple[str, ...], max_requests_per_24h: int) -> PolicyDecision:
    if kind in HUMAN_ONLY:
        return _deny("P-002", f"'{kind}' is human-only; the agent cannot perform it.", security=True)
    if kind not in AGENT_ACTIONS:
        return _deny("P-001", f"'{kind}' is not an allowed agent action.", security=True)
    bad_keys = FORBIDDEN_ARG_KEYS & {k.lower() for k in payload}
    if bad_keys:
        return _deny("P-011", f"argument(s) {sorted(bad_keys)} cannot be set by the agent; "
                              "recipients and endpoints come from master data only.", security=True)
    if not shipment_id and kind != "create_broker_task":
        return _deny("P-003", "action requires a matched shipment record.")
    if kind == "set_shipment_hold":
        if outcome not in ("NON_COMPLIANT", "NEEDS_REVIEW"):
            return _deny("P-010", f"hold requires a NON_COMPLIANT or NEEDS_REVIEW assessment (got {outcome}).")
        if not payload.get("finding_codes"):
            return _deny("P-012", "hold requires at least one supporting finding.")
        return PolicyDecision(True, "P-010", "hold allowed: assessment requires review.")
    if kind == "create_broker_task":
        if payload.get("escalation"):
            # P-026: escalate once per request cycle, and only after the follow-up ran its course: the one reminder
            # was attempted (sent, outcome unknown, or blocked by policy) or the supplier replied without a fix.
            req = db.one("SELECT created_at FROM actions WHERE kind='request_supplier_documents' AND shipment_id=? "
                         "AND status='COMPLETED' ORDER BY created_at DESC LIMIT 1", (shipment_id,))
            if not req:
                return _deny("P-026", "escalation requires a completed document request first.")
            rem = db.one("SELECT 1 FROM actions WHERE kind='send_supplier_reminder' AND shipment_id=? AND created_at >= ? "
                         "AND status IN ('COMPLETED','OUTCOME_UNKNOWN','BLOCKED')", (shipment_id, req["created_at"]))
            sh = db.one("SELECT last_supplier_reply_at FROM shipments WHERE id=?", (shipment_id,)) or {}
            replied = bool(sh.get("last_supplier_reply_at") and sh["last_supplier_reply_at"] >= req["created_at"])
            if not (rem or replied):
                return _deny("P-026", "escalation requires the reminder step first (or a reply that did not resolve it).")
            dup = db.one("SELECT 1 FROM broker_tasks WHERE shipment_id=? AND title LIKE 'ESCALATION%' AND created_at >= ?",
                         (shipment_id, req["created_at"]))
            if dup:
                return _deny("P-026", "this request cycle has already been escalated.")
            return PolicyDecision(True, "P-026", "escalation to a person allowed (follow-up exhausted).")
        return PolicyDecision(True, "P-030", "broker task allowed (local, reversible).")
    if kind in ("request_supplier_documents", "send_supplier_reminder"):
        if not payload.get("missing_items"):
            return _deny("P-024", "no missing items to request.")
        sup = db.one("SELECT s.* FROM suppliers s JOIN shipments sh ON sh.supplier_id = s.id WHERE sh.id=?",
                     (shipment_id,))
        if not sup or not sup.get("contact_email"):
            return _deny("P-022", "no trusted supplier contact in master data for this shipment.")
        domain = sup["contact_email"].rsplit("@", 1)[-1].lower()
        if not any(domain == d or domain.endswith("." + d) for d in domain_allowlist):
            return _deny("P-022", f"supplier domain '{domain}' is not in the sandbox allowlist.")
    if kind == "send_supplier_reminder":
        req = db.one("SELECT created_at FROM actions WHERE kind='request_supplier_documents' AND shipment_id=? "
                     "AND status='COMPLETED' ORDER BY created_at DESC LIMIT 1", (shipment_id,))
        if not req:
            return _deny("P-025", "a reminder requires a completed document request first.")
        sh = db.one("SELECT status, last_supplier_reply_at FROM shipments WHERE id=?", (shipment_id,)) or {}
        if sh.get("status") != "ON_HOLD":
            return _deny("P-025", "the shipment is no longer on hold; no reminder needed.")
        if sh.get("last_supplier_reply_at") and sh["last_supplier_reply_at"] >= req["created_at"]:
            return _deny("P-025", "the supplier has replied since the request; no reminder.")
        n = db.one("SELECT COUNT(*) AS n FROM actions WHERE kind='send_supplier_reminder' AND shipment_id=? "
                   "AND created_at >= ? AND status IN ('COMPLETED','OUTCOME_UNKNOWN','PENDING')",
                   (shipment_id, req["created_at"]))
        if n and n["n"] >= MAX_REMINDERS_PER_SHIPMENT:
            return _deny("P-025", f"at most {MAX_REMINDERS_PER_SHIPMENT} reminder per document request.")
        esc = db.one("SELECT 1 FROM broker_tasks WHERE shipment_id=? AND title LIKE 'ESCALATION%' AND created_at >= ?",
                     (shipment_id, req["created_at"]))
        if esc:
            return _deny("P-025", "this request cycle was escalated to a person; the agent sends nothing more for it.")
        return PolicyDecision(True, "P-025", "one reminder allowed: request completed, no reply, still on hold.")
    if kind == "request_supplier_documents":
        since = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds").replace("+00:00", "Z")
        n = db.one("SELECT COUNT(*) AS n FROM actions WHERE kind='request_supplier_documents' AND shipment_id=? "
                   "AND status IN ('COMPLETED','OUTCOME_UNKNOWN','PENDING') AND created_at >= ?", (shipment_id, since))
        if n and n["n"] >= max_requests_per_24h:
            return _deny("P-023", f"rate limit: at most {max_requests_per_24h} supplier request(s) per shipment per 24h.")
        return PolicyDecision(True, "P-020", f"supplier request allowed to master-data contact ({domain}).")
    return _deny("P-001", "unhandled action")
