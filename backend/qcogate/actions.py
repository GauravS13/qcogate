"""Action executor: policy gate, DB-enforced idempotency, kill-switch checks, audit trail.

Lifecycle: PENDING -> COMPLETED | FAILED | BLOCKED | CANCELLED | OUTCOME_UNKNOWN.
The idempotency key is UNIQUE in SQLite, so a resumed or duplicated run can never repeat an action.
A PENDING row left behind by a crash is marked OUTCOME_UNKNOWN and is never re-sent.
"""
from __future__ import annotations

import asyncio
import hashlib
import smtplib
import sqlite3
from email.message import EmailMessage
from pathlib import Path

from .audit import AuditLog, canonical
from .config import Settings
from .control import Cancelled, RunControl
from .db import Database, dumps, new_id, utcnow
from .policy import check_action

SUPPLIER_TEMPLATE = """Dear {supplier},

QCOGate (automated compliance check for {importer}) reviewed the documents for PO {po}.
Before this shipment can proceed, please provide:

{items}

This is an automated request from a sandbox system. Reply to this address with the documents attached.
Reference: {investigation_id}
"""


REMINDER_TEMPLATE = """Dear {supplier},

This is a reminder from QCOGate (automated compliance check for {importer}) about PO {po}.
On {requested_on} we asked for the documents below and have not received them yet:

{items}

The shipment stays on hold until they arrive. This is the only reminder we will send; after it, the
case goes to a person on our side. Reply to this address with the documents attached.
Reference: {investigation_id}
"""

# Kinds that send email: a send that may have happened is never repeated (OUTCOME_UNKNOWN).
EMAIL_KINDS = {"request_supplier_documents", "send_supplier_reminder"}


class NotSent(Exception):
    """The message certainly did not leave this process, e.g. connection refused before any data was sent."""


# Statuses in which an action may be attempted again with the same idempotency key.
RETRYABLE = {
    "set_shipment_hold": {"PENDING", "CANCELLED", "FAILED", "OUTCOME_UNKNOWN", "BLOCKED"},
    "create_broker_task": {"PENDING", "CANCELLED", "FAILED", "OUTCOME_UNKNOWN", "BLOCKED"},
    "request_supplier_documents": {"CANCELLED", "FAILED", "BLOCKED"},   # never after COMPLETED or OUTCOME_UNKNOWN
    "send_supplier_reminder": {"CANCELLED", "FAILED", "BLOCKED"},
}


def idem_key(kind: str, shipment_id: str, parts: dict) -> str:
    return hashlib.sha256(f"{kind}|{shipment_id}|{canonical(parts)}".encode()).hexdigest()[:32]


class ActionExecutor:
    def __init__(self, settings: Settings, db: Database, audit: AuditLog):
        self.s, self.db, self.audit = settings, db, audit

    async def execute(self, kind: str, *, ctl: RunControl, shipment_id: str | None, outcome: str | None,
                      payload: dict, idem_parts: dict) -> dict:
        inv = ctl.investigation_id
        ctl.check()  # kill switch: no new actions
        decision = check_action(kind, payload, db=self.db, shipment_id=shipment_id, outcome=outcome,
                                domain_allowlist=self.s.supplier_domain_allowlist,
                                max_requests_per_24h=self.s.max_supplier_requests_per_24h)
        key = idem_key(kind, shipment_id or "-", idem_parts)
        existing = self.db.one("SELECT * FROM actions WHERE idem_key=?", (key,))
        status = "PENDING" if decision.allowed else "BLOCKED"
        now = utcnow()
        if existing:
            prev = existing["status"]
            if kind in EMAIL_KINDS and prev == "PENDING":
                # A crashed run may or may not have sent this email: outcome unknown, never re-sent blindly.
                self.db.execute("UPDATE actions SET status='OUTCOME_UNKNOWN', updated_at=? WHERE id=?",
                                (utcnow(), existing["id"]))
                prev = existing["status"] = "OUTCOME_UNKNOWN"
            if prev not in RETRYABLE.get(kind, set()):
                self.audit.append("ACTION_DUPLICATE_SKIPPED", {"kind": kind, "action_id": existing["id"],
                                                               "status": prev}, investigation_id=inv)
                return {**existing, "duplicate": True}
            # Retry on the same row: local actions are safe to repeat, and supplier mail only when it was surely not sent.
            action_id = existing["id"]
            self.db.execute("UPDATE actions SET status=?, payload=?, policy_rule=?, policy_reason=?, updated_at=? "
                            "WHERE id=?", (status, dumps(payload), decision.rule_id, decision.reason, now, action_id))
            self.audit.append("ACTION_RETRY", {"kind": kind, "action_id": action_id, "previous_status": prev},
                              investigation_id=inv)
        else:
            action_id = new_id("ACT")
            try:
                self.db.execute(
                    "INSERT INTO actions(id, investigation_id, shipment_id, kind, idem_key, status, payload, policy_rule, "
                    "policy_reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (action_id, inv, shipment_id, kind, key, status, dumps(payload), decision.rule_id, decision.reason,
                     now, now))
            except sqlite3.IntegrityError:
                # Another process (e.g. the follow-up CLI next to the server) inserted the same action first: the
                # UNIQUE key did its job. Report a duplicate instead of crashing, and never run it twice.
                dup = self.db.one("SELECT * FROM actions WHERE idem_key=?", (key,)) or {"status": "UNKNOWN"}
                self.audit.append("ACTION_DUPLICATE_SKIPPED", {"kind": kind, "action_id": dup.get("id"),
                                                               "status": dup.get("status"), "race": True},
                                  investigation_id=inv)
                return {**dup, "duplicate": True}
        self.audit.append("POLICY_DECISION", {"action_id": action_id, "kind": kind, "allowed": decision.allowed,
                                              "rule_id": decision.rule_id, "reason": decision.reason},
                          investigation_id=inv)
        if not decision.allowed:
            if decision.security_event:
                self.audit.append("SECURITY_EVENT", {"type": "BLOCKED_ACTION", "kind": kind, "rule_id": decision.rule_id,
                                                     "reason": decision.reason}, investigation_id=inv)
            return {"id": action_id, "kind": kind, "status": "BLOCKED", "policy_rule": decision.rule_id,
                    "policy_reason": decision.reason}
        try:
            ctl.check()  # last gate before any side effect; a kill here means nothing was sent
        except Cancelled as exc:
            self._finish(action_id, inv, kind, "CANCELLED", {"error": str(exc), "sent": False})
            raise
        try:
            result = await self._run(kind, action_id, inv, shipment_id, payload)
            final = "COMPLETED"
        except asyncio.CancelledError:
            # Killed mid-action. An SMTP send in progress may still complete, so its outcome is unknown.
            final = "OUTCOME_UNKNOWN" if kind in EMAIL_KINDS else "CANCELLED"
            self._finish(action_id, inv, kind, final, {"error": "cancelled mid-action"})
            raise
        except NotSent as exc:
            final, result = "FAILED", {"error": str(exc)[:300], "sent": False}
        except Exception as exc:
            final = "OUTCOME_UNKNOWN" if kind in EMAIL_KINDS else "FAILED"
            result = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        self._finish(action_id, inv, kind, final, result)
        return {"id": action_id, "kind": kind, "status": final, "result": result,
                "policy_rule": decision.rule_id, "policy_reason": decision.reason}

    def _finish(self, action_id: str, inv: str, kind: str, status: str, result: dict) -> None:
        self.db.execute("UPDATE actions SET status=?, result=?, updated_at=? WHERE id=?",
                        (status, dumps(result), utcnow(), action_id))
        self.audit.append("ACTION_" + status, {"action_id": action_id, "kind": kind, "result": result},
                          investigation_id=inv)

    # ---- handlers -----------------------------------------------------------------------------
    async def _run(self, kind: str, action_id: str, inv: str, shipment_id: str, payload: dict) -> dict:
        if kind == "set_shipment_hold":
            prev = self.db.one("SELECT status FROM shipments WHERE id=?", (shipment_id,))
            if not prev:
                raise ValueError(f"shipment {shipment_id} not found")
            # New evidence re-holds even a shipment a human released earlier. Holding is reversible and fails safe.
            self.db.execute("UPDATE shipments SET status='ON_HOLD', hold_reason=?, updated_at=? WHERE id=?",
                            (payload["reason"], utcnow(), shipment_id))
            return {"previous_status": prev["status"], "new_status": "ON_HOLD"}
        if kind == "create_broker_task":
            tid = new_id("TASK")
            self.db.execute("INSERT INTO broker_tasks(id, shipment_id, investigation_id, title, body, created_at) "
                            "VALUES (?,?,?,?,?,?)", (tid, shipment_id or "UNASSIGNED", inv, payload["title"], dumps(payload["body"]), utcnow()))
            return {"task_id": tid}
        if kind == "request_supplier_documents":
            row = self.db.one("SELECT s.name AS supplier, s.contact_email, i.name AS importer, sh.po_number "
                              "FROM shipments sh JOIN suppliers s ON s.id=sh.supplier_id "
                              "JOIN importers i ON i.id=sh.importer_id WHERE sh.id=?", (shipment_id,))
            msg = EmailMessage()
            msg["From"] = self.s.smtp_from
            msg["To"] = row["contact_email"]          # master data only, never document text
            msg["Subject"] = f"[QCOGate] Documents needed for PO {row['po_number']}"
            msg["X-QCOGate-Investigation"] = inv
            msg.set_content(SUPPLIER_TEMPLATE.format(
                supplier=row["supplier"], importer=row["importer"], po=row["po_number"], investigation_id=inv,
                items="\n".join(f"  - {i}" for i in payload["missing_items"])))
            await asyncio.to_thread(self._send, msg, action_id)
            return {"to": row["contact_email"], "transport": self.s.mail_transport}
        if kind == "send_supplier_reminder":
            row = self.db.one("SELECT s.name AS supplier, s.contact_email, i.name AS importer, sh.po_number "
                              "FROM shipments sh JOIN suppliers s ON s.id=sh.supplier_id "
                              "JOIN importers i ON i.id=sh.importer_id WHERE sh.id=?", (shipment_id,))
            msg = EmailMessage()
            msg["From"] = self.s.smtp_from
            msg["To"] = row["contact_email"]          # master data only, never document text
            msg["Subject"] = f"[QCOGate] Reminder: documents still needed for PO {row['po_number']}"
            msg["X-QCOGate-Investigation"] = inv
            msg.set_content(REMINDER_TEMPLATE.format(
                supplier=row["supplier"], importer=row["importer"], po=row["po_number"], investigation_id=inv,
                requested_on=str(payload.get("requested_on", ""))[:10],
                items="\n".join(f"  - {i}" for i in payload["missing_items"])))
            await asyncio.to_thread(self._send, msg, action_id)
            return {"to": row["contact_email"], "transport": self.s.mail_transport}
        raise ValueError(f"no handler for {kind}")

    def _send(self, msg: EmailMessage, action_id: str) -> None:
        if self.s.mail_transport == "smtp":
            try:
                smtp = smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=15)
            except OSError as exc:  # could not connect, so nothing was sent
                raise NotSent(f"SMTP connect failed: {exc}") from exc
            with smtp:
                smtp.send_message(msg)  # failures from here on have an unknown outcome
        else:  # folder transport, for tests and setups without Docker
            out: Path = self.s.outbox_folder
            try:
                out.mkdir(parents=True, exist_ok=True)
                (out / f"{action_id}.eml").write_bytes(bytes(msg))
            except OSError as exc:
                raise NotSent(f"outbox write failed: {exc}") from exc
