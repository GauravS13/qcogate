"""Shipment journey: one read-only, time-ordered story of everything that happened to a shipment.

It joins investigations, actions, broker tasks and audit events. Ordering uses the audit log's global sequence
number (timestamps only have one-second resolution), and items without their own sequence are placed right after
the last item that is not newer than them."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .db import Database

# audit events worth a step: event type -> (kind, actor, title)
_AUDIT = {
    "TRIGGER_EMAIL_RECEIVED": ("EMAIL_RECEIVED", "SUPPLIER", "Email received"),
    "SUPPLIER_REPLY_RECEIVED": ("SUPPLIER_REPLY", "SUPPLIER", "Supplier replied"),
    "FOLLOWUP_DUE": ("FOLLOWUP_DUE", "SYSTEM", "Supplier silent: follow-up due"),
    "FOLLOWUP_STOPPED": ("FOLLOWUP_STOPPED", "AGENT", "STOPPED: agent will send nothing more, a person decides"),
    "DATE_TRIGGER": ("DATE_TRIGGER", "SYSTEM", "A date passed: shipment re-checked"),
    "TRIGGER_DATE_REACHED": ("DATE_TRIGGER", "SYSTEM", "A date was reached: shipment re-checked"),
    "TRIGGER_REGULATION_CHANGE": ("REGULATION_CHANGE", "SYSTEM", "Regulation changed: shipment re-checked"),
    "RUN_CANCELLED": ("RUN_CANCELLED", "SYSTEM", "Run cancelled"),
    "RUN_FAILED": ("RUN_FAILED", "SYSTEM", "Run failed"),
    "WAITING_FOR_LLM": ("WAITING_FOR_LLM", "SYSTEM", "Waiting for the language model"),
    "LLM_GAVE_UP": ("LLM_GAVE_UP", "SYSTEM", "Gave up waiting for the language model"),
    "HUMAN_RELEASED_SHIPMENT": ("HUMAN_RELEASED", "HUMAN", "Released by a person"),
}
_ACTION_TITLE = {
    "set_shipment_hold": "Shipment held",
    "request_supplier_documents": "Documents requested from supplier",
    "send_supplier_reminder": "One reminder sent",
}
_OUTCOME_TITLE = {"COMPLIANT": "Assessed: looks compliant (not a release)", "NON_COMPLIANT": "Assessed: non-compliant",
                  "NEEDS_REVIEW": "Assessed: needs review"}


def _parse(ts: str | None) -> datetime:
    try:
        d = datetime.fromisoformat((ts or "").replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except ValueError:
        return datetime.min.replace(tzinfo=timezone.utc)


def _json(s: Any) -> Any:
    if not isinstance(s, str):
        return s
    try:
        return json.loads(s)
    except ValueError:
        return None


def build_journey(db: Database, shipment_id: str) -> dict | None:
    """Return the journey for a shipment, or None if the shipment does not exist."""
    sh = db.one("SELECT s.*, su.name AS supplier_name FROM shipments s "
                "LEFT JOIN suppliers su ON su.id = s.supplier_id WHERE s.id=?", (shipment_id,))
    if sh is None:
        return None
    invs = db.query("SELECT * FROM investigations WHERE shipment_id=? ORDER BY started_at, rowid", (shipment_id,))
    inv_ids = {i["id"] for i in invs}
    marks = ",".join("?" * len(inv_ids)) or "NULL"

    # ---- audit events ---------------------------------------------------------------------------------
    # Events tied to the shipment's investigations, plus the few kinds that can be written without one (older human
    # releases). The text match is limited to those kinds and escapes LIKE wildcards in the id.
    esc = shipment_id.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = db.query(f"SELECT seq, investigation_id, ts, actor, event_type, data FROM audit_events "
                    f"WHERE investigation_id IN ({marks}) OR (investigation_id IS NULL AND "
                    f"event_type IN ('HUMAN_RELEASED_SHIPMENT') AND data LIKE ? ESCAPE '\\') ORDER BY seq",
                    (*inv_ids, f"%{esc}%"))
    events = []
    for r in rows:
        d = _json(r["data"])
        d = d if isinstance(d, dict) else {}
        if r["investigation_id"] in inv_ids or d.get("shipment_id") == shipment_id:
            events.append({**r, "d": d})
    policy_seq: dict[str, int] = {}
    completed_seq: dict[str, int] = {}
    for e in events:
        if e["event_type"] == "POLICY_DECISION" and e["d"].get("action_id"):
            policy_seq.setdefault(e["d"]["action_id"], e["seq"])
        if e["event_type"] == "RUN_COMPLETED" and e["investigation_id"]:
            completed_seq[e["investigation_id"]] = e["seq"]

    items: list[dict] = []          # each: {"step": dict, "seq": float | None}

    def add(seq, at, kind, actor, title, **kw):
        step = {"at": at, "kind": kind, "actor": actor, "title": title, "detail": kw.pop("detail", None),
                "investigation_id": kw.pop("investigation_id", None), "rule": kw.pop("rule", None),
                "outcome": kw.pop("outcome", None), "status": kw.pop("status", None)}
        items.append({"step": step, "seq": seq})

    triggered: set = set()
    for e in events:
        spec = _AUDIT.get(e["event_type"])
        if not spec:
            continue
        kind, actor, title = spec
        d, et = e["d"], e["event_type"]
        detail = None
        rule = None
        if et == "TRIGGER_EMAIL_RECEIVED":
            detail = f"From {d.get('from', '?')}: {d.get('subject', '')}".rstrip(": ")
            triggered.add(e["investigation_id"])
        elif et.startswith("TRIGGER_") or et == "DATE_TRIGGER":
            detail = d.get("reason") or d.get("kind")
            triggered.add(e["investigation_id"])
        elif et == "SUPPLIER_REPLY_RECEIVED":
            detail = d.get("note")
        elif et == "FOLLOWUP_DUE":
            rule, detail = d.get("rule"), f"No reply after {int(d.get('waited_s', 0)) // 3600} h"
        elif et == "FOLLOWUP_STOPPED":
            detail = d.get("reason")
        elif et == "HUMAN_RELEASED_SHIPMENT":
            detail = d.get("note") or None
        elif et in ("RUN_CANCELLED", "RUN_FAILED", "LLM_GAVE_UP", "WAITING_FOR_LLM"):
            detail = d.get("reason")
        add(e["seq"], e["ts"], kind, actor, title, detail=detail, investigation_id=e["investigation_id"], rule=rule)

    # ---- investigations: a start step only when no trigger event exists; an assessment when finished -----
    for i in invs:
        if i["id"] not in triggered:
            add(None, i["started_at"], "INVESTIGATION_STARTED", "SYSTEM", f"Investigation started ({i['trigger']})",
                investigation_id=i["id"], status=i["state"])
        if i["finished_at"] and i["outcome"]:
            cs = completed_seq.get(i["id"])
            add(cs + 0.5 if cs else None, i["finished_at"], "ASSESSED", "AGENT",
                _OUTCOME_TITLE.get(i["outcome"], f"Assessed: {i['outcome']}"),
                investigation_id=i["id"], outcome=i["outcome"], status=i["state"])

    # ---- actions (one step each; their POLICY_DECISION / ACTION_* events are not repeated) ---------------
    tasks = {t["id"]: t for t in db.query("SELECT * FROM broker_tasks WHERE shipment_id=?", (shipment_id,))}
    used_tasks: set[str] = set()
    acts = db.query(f"SELECT * FROM actions WHERE shipment_id=? OR investigation_id IN ({marks}) "
                    f"ORDER BY created_at, rowid", (shipment_id, *inv_ids))
    for a in acts:
        payload = _json(a["payload"])
        payload = payload if isinstance(payload, dict) else {}
        result = _json(a["result"])
        result = result if isinstance(result, dict) else {}
        kind, title, detail = a["kind"], _ACTION_TITLE.get(a["kind"], a["kind"].replace("_", " ").capitalize()), None
        if a["kind"] == "create_broker_task":
            t = tasks.get(result.get("task_id"))
            if t:
                used_tasks.add(t["id"])
            title = payload.get("title") or (t or {}).get("title") or "Broker task created"
            kind = ("ESCALATION" if title.startswith("ESCALATION") else
                    "RELEASE_CANDIDATE" if title.startswith("Release candidate") else "BROKER_TASK")
            if t:
                detail = f"Task {t['status'].lower()}"
        elif a["kind"] == "set_shipment_hold":
            detail = payload.get("reason")
        elif a["kind"] == "request_supplier_documents":
            detail = "; ".join(payload.get("missing_items") or [])[:300] or None
        if a["status"] == "BLOCKED":
            title, detail = f"Blocked by policy: {title}", a.get("policy_reason")
        add(policy_seq.get(a["id"]), a["created_at"], kind, "AGENT", title, detail=detail,
            investigation_id=a["investigation_id"], rule=a["policy_rule"], status=a["status"])

    for t in tasks.values():          # tasks not created through an action we saw (e.g. seeded)
        if t["id"] not in used_tasks:
            add(None, t["created_at"], "BROKER_TASK", "AGENT", t["title"], detail=f"Task {t['status'].lower()}",
                investigation_id=t["investigation_id"], status=t["status"])

    # ---- order: by audit sequence; unsequenced items go right after the last item not newer than them -----
    anchored = [(_parse(x["step"]["at"]), x["seq"]) for x in items if x["seq"] is not None]
    for n, x in enumerate(items):
        if x["seq"] is None:
            at = _parse(x["step"]["at"])
            prior = [s for t, s in anchored if t <= at]
            x["seq"] = (max(prior) if prior else 0) + 0.4
        x["n"] = n
    items.sort(key=lambda x: (x["seq"], x["n"]))

    return {
        "shipment": {"id": sh["id"], "po_number": sh["po_number"], "reference": sh["reference"],
                     "status": sh["status"], "assessment": sh["assessment"], "hold_reason": sh["hold_reason"],
                     "supplier_id": sh["supplier_id"], "supplier": sh["supplier_name"]},
        "steps": [x["step"] for x in items],
    }
