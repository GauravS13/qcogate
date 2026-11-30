"""Date watcher: the agent acts on dates, with no new input.

Two triggers, both deterministic (no LLM decides or acts here):
  1. A QCO implementation date is reached. For every open shipment (OPEN / ON_HOLD) whose latest completed
     assessment matched a product that is now mandatory for the general-enterprise category, and was evaluated
     BEFORE that date, the shipment is re-evaluated through Investigator.start_reevaluation (stored extractions, no
     LLM call) as of the scan date. The new decision then flows through the normal policy-gated actions.
  2. A BIS licence expires. For open shipments whose last assessment relied on a licence: ONE broker task
     "Licence <no> expires on <date>" when the expiry is within LICENCE_EXPIRY_WARN_DAYS, and one re-evaluation once
     the expiry date has passed (the validity check then fails).
Every firing is recorded in the kv table, so repeated scans and restarts never re-fire. Nothing happens while the
kill switch is engaged (and nothing is recorded, so it fires after a human resets it). The watcher only proposes;
releasing a hold stays human-only (agent.py turns a COMPLIANT re-assessment into a release-candidate task).
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import date

from .audit import AuditLog
from .certificates import RegistryEntry
from .config import Settings
from .control import Cancelled, KillSwitch, RunControl
from .db import Database
from .grounding import ground, norm_key, parse_date
from .models import Quoted

_UNSAFE_LICENCE_CHARS = re.compile(r"[^A-Za-z0-9 ._:/-]")   # same safe set as agent._SAFE_TOKEN


def _safe_licence(no: str) -> str:
    """A licence number goes into broker-task titles: safe characters only, whitespace collapsed, 40 chars max."""
    return " ".join(_UNSAFE_LICENCE_CHARS.sub("", no).split())[:40].strip()


class DateWatcher:
    def __init__(self, settings: Settings, db: Database, audit: AuditLog, investigator, killswitch: KillSwitch):
        self.s, self.db, self.audit, self.inv, self.ks = settings, db, audit, investigator, killswitch

    # ---- persisted "already fired" markers ----------------------------------------------------------
    def _fired(self, key: str) -> bool:
        return self.db.one("SELECT 1 FROM kv WHERE key=?", (key,)) is not None

    def _claim(self, key: str) -> bool:
        """Atomically claim a trigger BEFORE acting on it. Only one scan (server loop, CLI in another process, or a
        restart) can ever win the INSERT; the losers skip. Released again if the action could not start."""
        return self.db.execute("INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO NOTHING",
                               (key, "1")).rowcount == 1

    def _release(self, keys: list[str]) -> None:
        for k in keys:
            self.db.execute("DELETE FROM kv WHERE key=?", (k,))

    # ---- what the last assessment relied on ----------------------------------------------------------
    def _latest(self, shipment_id: str) -> dict | None:
        return self.db.one("SELECT id, result_json, evaluated_as_of FROM investigations WHERE shipment_id=? "
                           "AND state='COMPLETED' AND result_json IS NOT NULL ORDER BY started_at DESC, rowid DESC "
                           "LIMIT 1", (shipment_id,))

    def _qco_products(self, result: dict) -> list[tuple[str, str, date]]:
        """(qco_id, product_key, general-enterprise implementation date) for each line that matched a QCO product."""
        out, seen = [], set()
        by_id = {r.qco_id: r for r in self.inv.records}
        for line in result.get("lines", []):
            q = line.get("qco") or {}
            rec = by_id.get(q.get("qco_id"))
            if not rec:
                continue
            for p in rec.products:
                if p.indian_standard != q.get("indian_standard"):
                    continue
                impl = p.implementation_date("GENERAL")
                if impl and (rec.qco_id, p.product_key) not in seen:
                    seen.add((rec.qco_id, p.product_key))
                    out.append((rec.qco_id, p.product_key, impl))
        return out

    def _licences(self, inv_id: str, unknown: list[str]) -> list[tuple[str, date]]:
        """(licence number, expiry) relied on by an investigation. The registry entry is authoritative (it is what the
        rules check); the date read from the licence copy is used only for licences not in the registry. Licences
        whose expiry cannot be determined are appended to `unknown`.
        documents.extraction is the raw extractor output, so each value counts only if it is grounded in that
        document's visible page text (the same text the investigation grounded against); others are ignored."""
        out: dict[str, date] = {}
        for d in self.db.query("SELECT id, extraction FROM documents WHERE investigation_id=? AND extraction IS NOT NULL",
                               (inv_id,)):
            try:
                ex = json.loads(d["extraction"])
                q_no = Quoted.model_validate(ex.get("licence_number") or {})
                q_until = Quoted.model_validate(ex.get("licence_valid_until") or {})
            except (ValueError, AttributeError):
                continue
            pages = [r["text"] for r in self.db.query("SELECT text FROM pages WHERE document_id=? ORDER BY page_no",
                                                      (d["id"],))]
            g_no = ground("licence_number", q_no, pages)
            if not g_no.ok:
                continue                                 # absent or ungrounded: not a licence the documents show
            no = (g_no.value or "").strip()
            label = _safe_licence(no)
            if not label:
                continue
            entry: RegistryEntry | None = next((e for e in self.inv.registry
                                                if norm_key(e.licence_number) == norm_key(no)), None)
            if entry is not None:
                # The registry is authoritative. If its date is unreadable we do NOT fall back to the supplier's copy
                # (a forged far-future date must not silence the warning).
                until = parse_date(entry.valid_until) if entry.valid_until else None
            else:
                g_until = ground("licence_valid_until", q_until, pages, kind="date")
                until = parse_date(g_until.value) if g_until.ok else None
            if until:
                out[label] = until
            else:
                unknown.append(label)
        return list(out.items())

    # ---- the scan --------------------------------------------------------------------------------------
    def due(self, today: date) -> list[dict]:
        """What WOULD fire as of `today`, without acting or recording anything (used by dry runs and by scan_once).
        One entry per shipment: every due trigger for that shipment is combined into ONE re-evaluation."""
        plan: list[dict] = []
        for sh in self.db.query("SELECT id, assessment FROM shipments WHERE status IN ('OPEN','ON_HOLD')"):
            last = self._latest(sh["id"])
            if not last:
                continue
            try:
                result = json.loads(last["result_json"])
            except ValueError:
                continue
            prev_as_of = parse_date(last["evaluated_as_of"]) or parse_date(result.get("evaluated_as_of"))
            reeval: list[tuple[str, dict]] = []          # (kv key, info)
            warn: list[tuple[str, str, date]] = []        # (kv key, licence, expiry)
            for qco_id, product_key, impl in self._qco_products(result):
                if impl > today or (prev_as_of and prev_as_of >= impl):
                    continue                             # not reached yet, or already assessed on/after the date
                key = f"datewatch:qco_effective|{qco_id}|{product_key}|{impl}|{sh['id']}"
                if not self._fired(key):
                    reeval.append((key, {"kind": "qco_effective", "qco_id": qco_id, "product": product_key,
                                         "date": impl.isoformat()}))
            unknown: list[str] = []
            for no, until in self._licences(last["id"], unknown):
                days_left = (until - today).days
                if days_left < 0:
                    if prev_as_of and prev_as_of > until:
                        continue                         # the last assessment already saw the expired licence
                    key = f"datewatch:licence_expired|{no}|{sh['id']}"
                    if not self._fired(key):
                        reeval.append((key, {"kind": "licence_expired", "licence": no, "date": until.isoformat()}))
                elif days_left <= self.s.licence_expiry_warn_days:
                    key = f"datewatch:licence_expiring|{no}|{sh['id']}"
                    if not self._fired(key):
                        warn.append((key, no, until))
            if reeval or warn or unknown:
                plan.append({"shipment": sh, "last": last, "reeval": reeval, "warn": warn, "unknown": unknown})
        return plan

    async def scan_once(self, today: date | None = None, *, dry_run: bool = False) -> list[str]:
        """Returns the ids of started re-evaluations and descriptions of created tasks (or, in a dry run, of what
        would happen). A dry run never acts and never records anything."""
        if self.ks.engaged and not dry_run:              # STOP ALL: nothing fires, nothing is recorded
            return []
        pinned = today is not None
        today = today or self.inv.as_of_override or date.today()
        as_of = today if pinned else None
        out: list[str] = []
        for item in self.due(today):
            sh, last = item["shipment"], item["last"]
            if dry_run:
                out += [f"WOULD re-evaluate {sh['id']}: " + "; ".join(i['kind'] for _, i in item["reeval"])] \
                    if item["reeval"] else []
                out += [f"WOULD create task: Licence {no} expires on {until} ({sh['id']})"
                        for _, no, until in item["warn"]]
                out += [f"licence {no} on {sh['id']}: expiry unknown" for no in item["unknown"]]
                continue
            if self.ks.engaged:                          # engaged mid-scan: stop quietly, nothing more starts
                break
            for no in item["unknown"]:
                key = f"datewatch:licence_unknown|{no}|{sh['id']}"
                if self._claim(key):
                    self.audit.append("LICENCE_EXPIRY_UNKNOWN", {"licence": no, "shipment_id": sh["id"],
                                                                 "note": "no readable expiry; no expiry watch possible"},
                                      investigation_id=last["id"])
            try:
                if item["reeval"]:
                    r = await self._reevaluate(sh["id"], last["id"], as_of, item["reeval"])
                    if r:
                        out.append(r)
                for key, no, until in item["warn"]:
                    r = await self._warn(sh, last["id"], key, no, until)
                    if r:
                        out.append(r)
            except Cancelled:
                return out                               # kill switch engaged mid-scan
        return out

    async def _reevaluate(self, shipment_id: str, previous: str, as_of: date | None,
                          items: list[tuple[str, dict]]) -> str | None:
        """ONE re-evaluation per shipment per scan, however many date triggers are due for it."""
        claimed = [k for k, _ in items if self._claim(k)]
        if not claimed:
            return None                                  # another scan got there first
        infos = [i for k, i in items if k in claimed]
        reason = "Date reached: " + "; ".join(
            f"{i['qco_id']}/{i['product']} mandatory from {i['date']}" if i["kind"] == "qco_effective"
            else f"licence {i['licence']} expired on {i['date']}" for i in infos)
        try:
            inv_id = await self.inv.start_reevaluation(shipment_id, previous, reason, trigger="DATE_REACHED",
                                                       as_of=as_of)
        except Exception as exc:                         # never wedge the scan; release so the next scan retries
            self._release(claimed)
            self.audit.append("DATE_TRIGGER_ERROR", {"triggers": infos, "shipment_id": shipment_id,
                                                     "error": f"{type(exc).__name__}: {exc}"[:300]},
                              investigation_id=previous)
            return None
        if inv_id is None:                               # kill switch: release, fire after a human reset
            self._release(claimed)
            return None
        self.audit.append("DATE_TRIGGER", {"kind": ",".join(sorted({i["kind"] for i in infos})), "triggers": infos,
                                           **{k: v for k, v in infos[0].items() if k != "kind"},
                                           "shipment_id": shipment_id,
                                           "action": "reevaluation_started", "reevaluation_of": previous},
                          investigation_id=inv_id)
        return inv_id

    async def _warn(self, sh: dict, previous: str, key: str, no: str, until: date) -> str | None:
        if not self._claim(key):
            return None                                  # another scan got there first
        ctl = RunControl(previous, self.ks)
        title = f"Licence {no} expires on {until}"
        try:
            res = await self.inv.executor.execute(
                "create_broker_task", ctl=ctl, shipment_id=sh["id"], outcome=sh["assessment"],
                payload={"title": title,
                         "body": {"note": "The BIS licence this shipment's assessment relied on is about to expire. "
                                          "Check that the licence is renewed before the goods are cleared. QCOGate "
                                          "will re-evaluate the shipment automatically once the expiry has passed.",
                                  "licence": no, "valid_until": until.isoformat()}},
                idem_parts={"licence": no, "shipment": sh["id"], "kind": "expiring"})
        except Cancelled:
            self._release([key])
            raise
        if res.get("status") != "COMPLETED" and not res.get("duplicate"):
            self._release([key])
            return None
        if res.get("duplicate"):
            return None
        self.audit.append("DATE_TRIGGER", {"kind": "licence_expiring", "licence": no, "date": until.isoformat(),
                                           "shipment_id": sh["id"], "action": "broker_task_created"},
                          investigation_id=previous)
        return f"TASK: {title} ({sh['id']})"

    async def loop(self) -> None:
        self.audit.append("DATE_WATCHER_STARTED", {"interval_s": self.s.datewatch_interval_s,
                                                   "warn_days": self.s.licence_expiry_warn_days})
        while True:
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.audit.append("DATE_WATCHER_ERROR", {"error": f"{type(exc).__name__}: {exc}"[:300]})
            await asyncio.sleep(max(1, self.s.datewatch_interval_s))
