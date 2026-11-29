"""Follow-up timer: the agent closes the loop when a supplier goes quiet, and then stops.

For every shipment that is ON HOLD with a completed document request and no verified supplier reply since:
  1. after FOLLOWUP_AFTER_S it sends ONE templated reminder to the master-data contact (policy P-025);
  2. after ESCALATE_AFTER_S more of silence it creates ONE escalation task for a person (policy P-026)
     and stops. Nothing more is ever sent for that shipment.
The limits live in policy.py, not here: this loop only proposes actions, and the executor's policy gate,
idempotency keys and kill-switch checks decide. A reply from the verified supplier (agent.py sets
shipments.last_supplier_reply_at) stops the timer. Disabled unless FOLLOWUP_ENABLED=1.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from .actions import ActionExecutor
from .audit import AuditLog
from .config import Settings
from .control import Cancelled, KillSwitch, RunControl
from .db import Database


def _ts(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class FollowUpScheduler:
    def __init__(self, settings: Settings, db: Database, audit: AuditLog, executor: ActionExecutor, ks: KillSwitch):
        self.s, self.db, self.audit, self.executor, self.ks = settings, db, audit, executor, ks

    def _open_requests(self) -> dict[str, dict]:
        """Latest completed document request per shipment that is still ON HOLD."""
        rows = self.db.query(
            "SELECT a.id, a.investigation_id, a.shipment_id, a.payload, a.created_at, sh.last_supplier_reply_at, "
            "sh.assessment FROM actions a JOIN shipments sh ON sh.id = a.shipment_id "
            "WHERE a.kind='request_supplier_documents' AND a.status='COMPLETED' AND sh.status='ON_HOLD' "
            "ORDER BY a.created_at")
        return {r["shipment_id"]: r for r in rows}      # later rows overwrite earlier ones

    async def scan_once(self, now: datetime | None = None) -> list[dict]:
        if self.ks.engaged:                             # STOP ALL: no follow-ups at all
            return []
        now = now or datetime.now(timezone.utc)
        done: list[dict] = []
        for sid, req in self._open_requests().items():
            asked = _ts(req["created_at"])
            if asked is None:
                continue
            # Everything below is scoped to THIS request cycle (a later request starts a fresh cycle).
            if self.db.one("SELECT 1 FROM broker_tasks WHERE shipment_id=? AND title LIKE 'ESCALATION%' "
                           "AND created_at >= ?", (sid, req["created_at"])):
                continue                                 # already escalated: the agent has stopped for this cycle
            replied = _ts(req["last_supplier_reply_at"])
            inv = req["investigation_id"]
            ctl = RunControl(inv, self.ks)
            items = (json.loads(req["payload"] or "{}") or {}).get("missing_items", [])
            rem = self.db.one("SELECT status, policy_reason, created_at, updated_at FROM actions "
                              "WHERE kind='send_supplier_reminder' AND shipment_id=? AND created_at >= ? "
                              "ORDER BY created_at DESC LIMIT 1", (sid, req["created_at"]))
            try:
                if replied and replied >= asked:
                    # The supplier answered; that reply was assessed on its own. If the shipment is STILL on hold
                    # long after it, with no newer request, the reply did not resolve it: a person must know.
                    if (now - replied).total_seconds() >= self.s.escalate_after_s:
                        done.append(await self._escalate(ctl, sid, req, items, rem,
                                                         "supplier replied but the shipment is still not cleared"))
                    continue
                retry_gap = min(600, max(self.s.followup_after_s, 1))
                if rem is None or (rem["status"] in ("FAILED", "CANCELLED")
                                   and (now - (_ts(rem["updated_at"]) or asked)).total_seconds() >= retry_gap):
                    waited = (now - asked).total_seconds()
                    if waited < self.s.followup_after_s:
                        continue
                    self.audit.append("FOLLOWUP_DUE", {"shipment_id": sid, "waited_s": int(waited),
                                                       "step": "reminder", "rule": "P-025"}, investigation_id=inv)
                    done.append(await self.executor.execute(
                        "send_supplier_reminder", ctl=ctl, shipment_id=sid, outcome=req["assessment"],
                        payload={"missing_items": items, "requested_on": req["created_at"]},
                        idem_parts={"shipment": sid, "reminder_for": req["id"]}))
                elif rem["status"] == "BLOCKED":
                    done.append(await self._escalate(ctl, sid, req, items, rem,
                                                     f"reminder blocked by policy ({rem['policy_reason']})"))
                elif rem["status"] in ("COMPLETED", "OUTCOME_UNKNOWN"):
                    sent = _ts(rem["updated_at"] or rem["created_at"]) or asked
                    if (now - sent).total_seconds() >= self.s.escalate_after_s:
                        done.append(await self._escalate(ctl, sid, req, items, rem,
                                                         "supplier silent after request and one reminder"))
            except Cancelled:
                return done                              # kill switch engaged mid-scan
            finally:
                try:
                    self.audit.export_trace(inv, self.s.traces_dir)
                except Exception:
                    pass
        return done

    async def _escalate(self, ctl: RunControl, sid: str, req: dict, items: list, rem: dict | None, reason: str) -> dict:
        r = await self.executor.execute(
            "create_broker_task", ctl=ctl, shipment_id=sid, outcome=req["assessment"],
            payload={"title": f"ESCALATION: {reason} ({sid})", "escalation": True,
                     "body": {"note": "QCOGate has stopped following up on this shipment; a person needs to take it "
                                      "from here. It will not email the supplier again for this request.",
                              "reason": reason, "requested_on": req["created_at"], "missing_items": items,
                              "reminder_status": rem["status"] if rem else None}},
            idem_parts={"shipment": sid, "escalation_for": req["id"]})
        if r.get("status") == "COMPLETED":
            sent = 1 + (1 if rem and rem["status"] == "COMPLETED" else 0)
            self.audit.append("FOLLOWUP_STOPPED", {"shipment_id": sid, "reason": reason, "emails_sent_this_cycle": sent,
                                                   "next": "a person decides; the agent sends nothing more"},
                              investigation_id=ctl.investigation_id)
        return r

    async def loop(self) -> None:
        while True:
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:                     # never crash the server; record and keep going
                self.audit.append("FOLLOWUP_ERROR", {"error": f"{type(exc).__name__}: {exc}"[:300]})
            await asyncio.sleep(max(1, self.s.followup_scan_s))
