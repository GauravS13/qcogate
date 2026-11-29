"""SQLite persistence. Each write runs in a transaction, and uniqueness constraints enforce idempotency."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS importers (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, enterprise_category TEXT NOT NULL DEFAULT 'GENERAL'
);
CREATE TABLE IF NOT EXISTS suppliers (
  id TEXT PRIMARY KEY, importer_id TEXT NOT NULL REFERENCES importers(id),
  name TEXT NOT NULL, contact_email TEXT NOT NULL, known_sender_domains TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS shipments (
  id TEXT PRIMARY KEY, importer_id TEXT NOT NULL REFERENCES importers(id),
  supplier_id TEXT REFERENCES suppliers(id), po_number TEXT, reference TEXT,
  status TEXT NOT NULL DEFAULT 'OPEN',            -- OPEN | ON_HOLD | READY_FOR_SIGNOFF | RELEASED
  hold_reason TEXT, assessment TEXT,              -- latest agent assessment (never a release)
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE(importer_id, po_number)
);
CREATE TABLE IF NOT EXISTS processed_messages (
  message_id TEXT PRIMARY KEY, investigation_id TEXT, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS investigations (
  id TEXT PRIMARY KEY, shipment_id TEXT REFERENCES shipments(id), trigger TEXT NOT NULL,
  source_ref TEXT, state TEXT NOT NULL, outcome TEXT, evaluated_as_of TEXT,
  started_at TEXT NOT NULL, finished_at TEXT, error TEXT,
  llm_calls INTEGER NOT NULL DEFAULT 0, cost_usd REAL NOT NULL DEFAULT 0, result_json TEXT
);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, investigation_id TEXT NOT NULL REFERENCES investigations(id),
  filename TEXT NOT NULL, sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL, page_count INTEGER,
  doc_type TEXT, status TEXT NOT NULL, storage_path TEXT, extraction TEXT,
  UNIQUE(investigation_id, sha256)
);
CREATE TABLE IF NOT EXISTS pages (
  document_id TEXT NOT NULL REFERENCES documents(id), page_no INTEGER NOT NULL, text TEXT NOT NULL,
  PRIMARY KEY(document_id, page_no)
);
CREATE TABLE IF NOT EXISTS evidence (
  id TEXT PRIMARY KEY, investigation_id TEXT NOT NULL, source_type TEXT NOT NULL, source_ref TEXT,
  document_id TEXT, page_no INTEGER, excerpt TEXT, sha256 TEXT, retrieved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
  id TEXT PRIMARY KEY, investigation_id TEXT NOT NULL, code TEXT NOT NULL, category TEXT NOT NULL,
  severity TEXT NOT NULL, description TEXT NOT NULL, evidence_ids TEXT NOT NULL DEFAULT '[]',
  requires_review INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS actions (
  id TEXT PRIMARY KEY, investigation_id TEXT NOT NULL, shipment_id TEXT, kind TEXT NOT NULL,
  idem_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL,      -- PENDING | COMPLETED | FAILED | BLOCKED | CANCELLED | OUTCOME_UNKNOWN
  payload TEXT NOT NULL, policy_rule TEXT, policy_reason TEXT, result TEXT,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS broker_tasks (
  id TEXT PRIMARY KEY, shipment_id TEXT NOT NULL, investigation_id TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN', created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, investigation_id TEXT, ts TEXT NOT NULL, actor TEXT NOT NULL,
  event_type TEXT NOT NULL, data TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_audit_inv ON audit_events(investigation_id);
CREATE INDEX IF NOT EXISTS idx_findings_inv ON findings(investigation_id);
"""

TERMINAL_STATES = {"COMPLETED", "CANCELLED", "FAILED"}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


class Database:
    """Thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        for ddl in ("ALTER TABLE investigations ADD COLUMN reuse_from TEXT",       # forward-only migrations
                    "ALTER TABLE investigations ADD COLUMN llm_wait_attempts INTEGER DEFAULT 0",
                    "ALTER TABLE investigations ADD COLUMN next_retry_at TEXT",
                    "ALTER TABLE shipments ADD COLUMN last_supplier_reply_at TEXT",
                    "ALTER TABLE investigations ADD COLUMN as_of TEXT"):
            try:
                self.conn.execute(ddl)
            except sqlite3.OperationalError:
                pass  # column already exists

    # ---- low level -------------------------------------------------------
    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, params)

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def transaction(self) -> "_Tx":
        return _Tx(self)

    def close(self) -> None:
        with self.lock:
            self.conn.close()


class _Tx:
    def __init__(self, db: Database):
        self.db = db

    def __enter__(self) -> sqlite3.Connection:
        self.db.lock.acquire()
        try:
            self.db.conn.execute("BEGIN IMMEDIATE")
        except BaseException:
            self.db.lock.release()  # never leak the lock if BEGIN fails (e.g. SQLITE_BUSY)
            raise
        return self.db.conn

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is None:
                self.db.conn.execute("COMMIT")
            else:
                self.db.conn.execute("ROLLBACK")
        finally:
            self.db.lock.release()


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def iter_rows(db: Database, sql: str, params: tuple = ()) -> Iterator[dict[str, Any]]:
    yield from db.query(sql, params)
