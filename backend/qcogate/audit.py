"""Append-only, hash-chained audit trail.

hash_n = SHA256(prev_hash || canonical_json(event_n))

Editing or deleting an event breaks the chain at that point, and `verify()` reports exactly where.
Deleting the most recent events can only be detected against a separately kept head hash, so
`verify(expected_head=...)` accepts one; the head is also written into exported traces.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .db import Database, utcnow
from .documents import redact_secrets

GENESIS = "0" * 64
_SECRET_KEY = re.compile(r"(api[_-]?key|token|password|secret|authorization)", re.I)


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def redact(obj: Any) -> Any:
    """Drop secret-looking values before anything is logged: whole values under a secret-looking key, and
    credential-shaped text inside any string value (e.g. an email subject "token: ghp_...")."""
    if isinstance(obj, dict):
        return {k: ("[REDACTED]" if _SECRET_KEY.search(str(k)) else redact(v)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return redact_secrets(obj)
    return obj


def _hash(prev_hash: str, body: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + canonical(body)).encode("utf-8")).hexdigest()


@dataclass
class VerifyResult:
    ok: bool
    checked: int
    head: str
    error: str | None = None
    broken_at_seq: int | None = None


class AuditLog:
    def __init__(self, db: Database, listener: Callable[[dict[str, Any]], None] | None = None):
        self.db = db
        self.listener = listener

    def append(self, event_type: str, data: dict[str, Any], *, actor: str = "QCOGATE_AGENT",
               investigation_id: str | None = None) -> dict[str, Any]:
        with self.db.transaction() as conn:
            event = self.append_in(conn, event_type, data, actor=actor, investigation_id=investigation_id)
        self.publish(event)
        return event

    def append_in(self, conn, event_type: str, data: dict[str, Any], *, actor: str = "QCOGATE_AGENT",
                  investigation_id: str | None = None) -> dict[str, Any]:
        """Append inside the CALLER's open transaction, so a state change and its audit event commit together or
        not at all. Call publish(event) after the transaction commits."""
        data = redact(data)
        row = conn.execute("SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else GENESIS
        body = {"ts": utcnow(), "investigation_id": investigation_id, "actor": actor,
                "event_type": event_type, "data": data}
        h = _hash(prev, body)
        cur = conn.execute(
            "INSERT INTO audit_events(investigation_id, ts, actor, event_type, data, prev_hash, hash) "
            "VALUES (?,?,?,?,?,?,?)",
            (investigation_id, body["ts"], actor, event_type, canonical(data), prev, h),
        )
        return {**body, "seq": cur.lastrowid, "prev_hash": prev, "hash": h}

    def publish(self, event: dict[str, Any]) -> None:
        if self.listener:
            self.listener(event)

    def head(self) -> str:
        row = self.db.one("SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1")
        return row["hash"] if row else GENESIS

    def verify(self, expected_head: str | None = None) -> VerifyResult:
        prev = GENESIS
        count = 0
        for row in self.db.query("SELECT * FROM audit_events ORDER BY seq ASC"):
            body = {"ts": row["ts"], "investigation_id": row["investigation_id"], "actor": row["actor"],
                    "event_type": row["event_type"], "data": json.loads(row["data"])}
            if row["prev_hash"] != prev:
                return VerifyResult(False, count, prev, "prev_hash mismatch (event removed or reordered)", row["seq"])
            if _hash(prev, body) != row["hash"]:
                return VerifyResult(False, count, prev, "hash mismatch (event edited)", row["seq"])
            prev = row["hash"]
            count += 1
        if expected_head and expected_head != prev:
            return VerifyResult(False, count, prev, "head mismatch (trailing events removed)")
        return VerifyResult(True, count, prev)

    def export_trace(self, investigation_id: str, out_dir: Path) -> Path:
        """Write one investigation's events as JSONL. The chain head is the last line."""
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{investigation_id}.jsonl"
        rows = self.db.query("SELECT * FROM audit_events WHERE investigation_id=? ORDER BY seq", (investigation_id,))
        with path.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(canonical({**r, "data": json.loads(r["data"])}) + "\n")
            fh.write(canonical({"event_type": "TRACE_HEAD", "global_head": self.head(), "exported_at": utcnow()}) + "\n")
        return path
