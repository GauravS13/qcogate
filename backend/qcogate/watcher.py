"""Regulation watcher.

Polls `regulatory_data/incoming/` every WATCH_INTERVAL_S seconds; this source and interval are stated
explicitly, and the watcher does not claim live Gazette monitoring. For each new QCO record it:
  1. validates it strictly: types, exact schema (rejecting unknown keys), S.O. format, dates, https sources on
     allowlisted government hosts with a sha256, and a trial load of the whole registry before anything is kept;
  2. marks it primary_verified ONLY if its rule content (S.O., Gazette date, supersessions, standards and dates)
     exactly matches the curated reading of that Gazette PDF in regulatory_data/trusted_sources.json, and that
     PDF's sha256 matches a local file. Any other record is kept but unverified, so affected assessments fail
     closed to NEEDS_REVIEW;
  3. never overwrites an existing registry file;
  4. re-evaluates every open shipment that has a completed assessment. This reuses grounded extractions, so it
     makes no LLM call and has no relevance guessing. Work is persisted as pending and survives a kill switch or
     error until it is scheduled.
Releasing a hold stays human-only: a relaxation only creates a "release candidate" broker task.
"""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

from .agent import Investigator
from .audit import AuditLog, canonical
from .config import Settings
from .db import Database
from .grounding import parse_date
from .regulatory import QCOProduct, QCORecord, in_force, load_registry

SOURCE_HOSTS = ("egazette.gov.in", "bis.gov.in", "dpiit.gov.in")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_SO = re.compile(r"^S\.O\. \d+\(E\)$")
_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_RECORD_KEYS = {f.name for f in dataclasses.fields(QCORecord)} - {"path"}
_PRODUCT_KEYS = {f.name for f in dataclasses.fields(QCOProduct)}
_PRODUCT_REQUIRED = {"product_key", "description", "indian_standard", "required_terms", "any_terms", "implementation"}


def rule_fingerprint(rec: dict) -> str:
    """Hash of the rule content that decides outcomes. The curated reading of a Gazette must match it exactly."""
    core = {"so_number": rec.get("so_number"), "gazette_date": rec.get("gazette_date"),
            "supersedes": sorted(rec.get("supersedes") or []),
            "products": sorted(({"indian_standard": p.get("indian_standard"), "implementation": p.get("implementation")}
                                for p in rec.get("products") or []), key=lambda x: str(x["indian_standard"]))}
    return hashlib.sha256(canonical(core).encode()).hexdigest()


def _host_ok(url: str) -> tuple[bool, str]:
    try:
        u = urlsplit(url)
    except ValueError:
        return False, "unparsable source URL"
    host = (u.hostname or "").lower()
    if u.scheme != "https" or u.username or u.password or not host:
        return False, f"source URL must be plain https with no credentials: {url[:80]!r}"
    if not any(host == d or host.endswith("." + d) for d in SOURCE_HOSTS):
        return False, f"source host '{host}' is not an allowlisted government domain"
    return True, host


def validate_record(raw, known_ids: set[str], local_hashes: set[str], trusted: dict) -> tuple[bool, str, dict]:
    if not isinstance(raw, dict):
        return False, "record must be a JSON object", {}
    unknown = set(raw) - _RECORD_KEYS
    if unknown:
        return False, f"unknown keys {sorted(unknown)}", raw
    for k in ("qco_id", "title", "so_number", "gazette_date", "issuing_authority"):
        if not isinstance(raw.get(k), str) or not raw[k].strip():
            return False, f"missing or non-string field '{k}'", raw
    if not _ID.match(raw["qco_id"]):
        return False, "qco_id has unsafe characters", raw
    if not _SO.match(raw["so_number"]):
        return False, f"S.O. number not in the form 'S.O. 1234(E)': {raw['so_number']!r}", raw
    if parse_date(raw["gazette_date"]) is None:
        return False, "gazette_date is not a valid date", raw
    if raw["qco_id"] in known_ids:
        return False, f"{raw['qco_id']} is already in the registry", raw
    sup = raw.get("supersedes", [])
    if not isinstance(sup, list) or not all(isinstance(x, str) and x in known_ids for x in sup):
        return False, "supersedes must be a list of existing record ids", raw
    products = raw.get("products")
    if not isinstance(products, list) or not products:
        return False, "products must be a non-empty list", raw
    for p in products:
        if not isinstance(p, dict) or set(p) - _PRODUCT_KEYS or _PRODUCT_REQUIRED - set(p):
            return False, "each product needs exactly the known fields", raw
        impl = p["implementation"]
        if not isinstance(impl, dict) or not impl or any(parse_date(v) is None for v in impl.values() if isinstance(v, str)) \
                or not all(isinstance(v, str) for v in impl.values()):
            return False, f"invalid implementation dates for {p.get('indian_standard')!r}", raw
        if not all(isinstance(p[k], list) and all(isinstance(t, str) for t in p[k]) for k in ("required_terms", "any_terms")):
            return False, "required_terms/any_terms must be lists of strings", raw
    sources = raw.get("sources")
    if not isinstance(sources, list) or not sources:
        return False, "sources must be a non-empty list", raw
    for s in sources:
        if not isinstance(s, dict) or not isinstance(s.get("url"), str) or not _SHA.match(str(s.get("sha256", ""))):
            return False, "each source needs a url and a 64-hex sha256", raw
        ok, msg = _host_ok(s["url"])
        if not ok:
            return False, msg, raw
    fp = rule_fingerprint(raw)
    verified = any(s.get("type") == "GAZETTE" and s["sha256"] in local_hashes
                   and trusted.get(s["sha256"], {}).get("so_number") == raw["so_number"]
                   and trusted[s["sha256"]].get("rule_fingerprint") == fp for s in sources)
    rec = {**raw, "supersedes": sup, "exemptions": raw.get("exemptions", []), "notes": str(raw.get("notes", "")),
           "primary_verified": verified}
    note = ("rule content matches the curated reading of the local Gazette PDF" if verified else
            "not matched to a curated Gazette reading: accepted as NOT primary-verified (assessments fail closed)")
    return True, note, rec


def _local_hashes(sources_dir: Path) -> set[str]:
    return {hashlib.sha256(f.read_bytes()).hexdigest() for f in sources_dir.iterdir() if f.is_file()} \
        if sources_dir.is_dir() else set()


def _std_key(s: str) -> str:
    m = re.search(r"(\d+)", s or "")
    return m.group(1) if m else s


def _impl_map(records, as_of: date) -> dict[str, tuple[str, str]]:
    recs, _ = in_force(records, as_of)
    return {_std_key(p.indian_standard): (r.qco_id, json.dumps(p.implementation, sort_keys=True))
            for r in recs for p in r.products}


class RegulationWatcher:
    PENDING_KEY = "pending_reevaluations"

    def __init__(self, settings: Settings, db: Database, audit: AuditLog, investigator: Investigator):
        self.s, self.db, self.audit, self.inv = settings, db, audit, investigator
        self.incoming = settings.regulatory_dir / "incoming"
        self.rejected = self.incoming / "rejected"
        self.incoming.mkdir(parents=True, exist_ok=True)

    def _trusted(self) -> dict:
        f = self.s.regulatory_dir / "trusted_sources.json"
        try:
            return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        except ValueError:
            return {}

    # ---- pending re-evaluations (persisted, so a kill switch or error never loses them) ----------------------
    def _pending(self) -> list[dict]:
        row = self.db.one("SELECT value FROM kv WHERE key=?", (self.PENDING_KEY,))
        return json.loads(row["value"]) if row else []

    def _set_pending(self, items: list[dict]) -> None:
        self.db.execute("INSERT INTO kv(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (self.PENDING_KEY, json.dumps(items)))

    def _sync_registry(self) -> None:
        """Pick up registry changes made by other processes (e.g. the CLI), so in-memory state never goes stale."""
        qcos = self.s.regulatory_dir / "qcos"
        sig = tuple(sorted((p.name, p.stat().st_mtime_ns) for p in qcos.glob("*.json"))) if qcos.is_dir() else ()
        if sig != getattr(self, "_registry_sig", None):
            self.inv.reload_regulations()
            self._registry_sig = sig

    async def poll_once(self, as_of: date | None = None) -> list[str]:
        self._sync_registry()
        started = await self._drain_pending()
        for f in sorted(self.incoming.glob("*.json")):
            if self.inv.ks.engaged:
                break  # leave the file for after a human resets the kill switch
            try:
                self._process(f, as_of or self.inv.as_of_override or date.today())
            except Exception as exc:  # malformed input must never wedge the watcher or the registry
                self._reject(f, f"processing error: {type(exc).__name__}: {exc}"[:300])
        return started + await self._drain_pending()

    def _process(self, f: Path, as_of: date) -> None:
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            self._reject(f, f"unreadable JSON: {type(exc).__name__}")
            return
        known = {r.qco_id for r in self.inv.records}
        ok, note, rec = validate_record(raw, known, _local_hashes(self.s.regulatory_dir / "sources"), self._trusted())
        if not ok:
            self._reject(f, note)
            return
        qcos = self.s.regulatory_dir / "qcos"
        target = qcos / f"{rec['qco_id'].lower()}.json"
        if target.exists():
            self._reject(f, f"registry file {target.name} already exists; refusing to overwrite")
            return
        before = _impl_map(self.inv.records, as_of)
        target.write_text(json.dumps(rec, indent=2, ensure_ascii=False), encoding="utf-8")
        try:
            load_registry(self.s.regulatory_dir)            # trial-load the whole registry before committing
        except Exception as exc:
            target.unlink(missing_ok=True)
            self._reject(f, f"registry would not load with this record: {type(exc).__name__}")
            return
        f.unlink()
        self.inv.reload_regulations()
        self._registry_sig = None  # force a re-sync on the next poll
        after = _impl_map(self.inv.records, as_of)
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        self.audit.append("REGULATION_ADDED", {"qco_id": rec["qco_id"], "so_number": rec["so_number"],
                                               "gazette_date": rec["gazette_date"], "primary_verified": rec["primary_verified"],
                                               "validation": note, "changed_standards": [f"IS {c}" for c in changed],
                                               "evaluated_as_of": as_of.isoformat()})
        if not changed:
            return
        # Re-evaluate every open shipment with a completed assessment, including ones previously "not in scope".
        # It costs no LLM call, and it avoids guessing which shipments a new record might affect.
        items = self._pending()
        for sh in self.db.query("SELECT id FROM shipments WHERE status IN ('OPEN','ON_HOLD','READY_FOR_SIGNOFF')"):
            last = self.db.one("SELECT id FROM investigations WHERE shipment_id=? AND state='COMPLETED' "
                               "ORDER BY started_at DESC LIMIT 1", (sh["id"],))
            if last:
                items.append({"shipment_id": sh["id"], "previous": last["id"], "reason": f"regulation {rec['qco_id']}"})
        self._set_pending(items)

    async def _drain_pending(self) -> list[str]:
        started, remaining = [], []
        for item in self._pending():
            if self.inv.ks.engaged:
                remaining.append(item)
                continue
            try:
                inv = await self.inv.start_reevaluation(item["shipment_id"], item["previous"], item["reason"])
            except Exception as exc:
                self.audit.append("REEVALUATION_ERROR", {**item, "error": f"{type(exc).__name__}: {exc}"[:300]})
                remaining.append(item)
                continue
            if inv is None:
                remaining.append(item)
                continue
            self.audit.append("REEVALUATION_SCHEDULED", {**item, "investigation_id": inv})
            started.append(inv)
        self._set_pending(remaining)
        return started

    def _reject(self, f: Path, reason: str) -> None:
        self.rejected.mkdir(parents=True, exist_ok=True)
        try:
            f.replace(self.rejected / f.name)
        except OSError:
            pass
        self.audit.append("REGULATION_REJECTED", {"file": f.name, "reason": reason})

    async def loop(self, interval_s: int) -> None:
        self.audit.append("REGULATION_WATCHER_STARTED", {"folder": self.incoming.name, "interval_s": interval_s,
                                                         "note": "polls a local source-registry folder, not the live Gazette"})
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.audit.append("REGULATION_WATCHER_ERROR", {"error": f"{type(exc).__name__}: {exc}"[:300]})
            await asyncio.sleep(interval_s)
