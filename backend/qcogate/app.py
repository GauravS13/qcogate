"""Application wiring shared by the API server, the CLI and the tests."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from .agent import Investigator
from .audit import AuditLog
from .bus import EventBus
from .config import Settings, load_settings
from .control import KillSwitch
from .db import Database
from .inbox import FolderInbox, ImapInbox
from .llm import LLMClient
from .seed import seed
from .datewatch import DateWatcher
from .followup import FollowUpScheduler
from .watcher import RegulationWatcher


@dataclass
class App:
    settings: Settings
    db: Database
    audit: AuditLog
    bus: EventBus
    killswitch: KillSwitch
    llm: LLMClient
    investigator: Investigator
    watcher: RegulationWatcher
    followup: FollowUpScheduler
    datewatch: DateWatcher


def build_app(settings: Settings | None = None, llm: LLMClient | None = None) -> App:
    s = settings or load_settings()
    db = Database(s.db_path)
    seed(db)
    bus = EventBus()
    audit = AuditLog(db, listener=bus.publish)
    def _load() -> str | None:
        row = db.one("SELECT value FROM kv WHERE key='kill_switch'")
        return row["value"] if row else None

    def _save(value: str | None) -> None:
        db.execute("INSERT INTO kv(key, value) VALUES ('kill_switch', ?) "
                   "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (value,))

    ks = KillSwitch(_load, _save)  # persisted, so it stays engaged after a restart
    client = llm or LLMClient(s)
    inv = Investigator(s, db, audit, client, ks, bus)
    return App(s, db, audit, bus, ks, client, inv, RegulationWatcher(s, db, audit, inv),
               FollowUpScheduler(s, db, audit, inv.executor, ks), DateWatcher(s, db, audit, inv, ks))


def make_inbox(s: Settings):
    if s.inbox_mode == "imap":
        return ImapInbox(s.imap_host, s.imap_port, s.imap_user, s.imap_password)
    if s.inbox_mode == "folder":
        return FolderInbox(s.inbox_folder)
    return None


async def poll_once(app: App, inbox) -> list[str]:
    started: list[str] = []
    if inbox is None or app.killswitch.engaged:
        return started
    for em, handle in await asyncio.to_thread(inbox.fetch_new):
        if app.killswitch.engaged:
            break  # leave the email unacknowledged so it is processed after a human resets the switch
        inv_id = await app.investigator.start_from_email(em)
        if app.killswitch.engaged and inv_id is None:
            break
        await asyncio.to_thread(inbox.ack, handle)  # acknowledged only after the investigation is recorded (or deduplicated)
        if inv_id:
            started.append(inv_id)
    return started


async def poll_loop(app: App, inbox) -> None:
    app.audit.append("INBOX_WATCHER_STARTED", {"mode": app.settings.inbox_mode,
                                               "interval_s": app.settings.poll_interval_s})
    while True:
        try:
            await poll_once(app, inbox)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # inbox outage: log it, keep polling, never crash the server
            app.audit.append("INBOX_ERROR", {"error": f"{type(exc).__name__}: {exc}"[:300]})
        await asyncio.sleep(app.settings.poll_interval_s)
