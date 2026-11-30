"""Kill switch and run control.

`kill_all()` sets a global flag, persisted in SQLite so it survives a restart. The flag blocks every
new action and investigation, and the switch cancels each registered asyncio task, which aborts
in-flight httpx requests (LLM calls). Queued actions never start. An email the SMTP server has
already accepted cannot be recalled; such actions are recorded as OUTCOME_UNKNOWN, never as undone.
Only a human can reset the flag, through the admin-token endpoint.
All methods must be called on the event loop thread; the API endpoints are async for this reason.
"""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Callable


class Cancelled(Exception):
    pass


@dataclass
class RunControl:
    investigation_id: str
    killswitch: "KillSwitch"
    cancelled: asyncio.Event = field(default_factory=asyncio.Event)
    reason: str = ""

    def check(self) -> None:
        """Call before every tool call or action. Raises if the run must stop."""
        if self.killswitch.engaged:
            raise Cancelled(f"kill switch engaged: {self.killswitch.reason}")
        if self.cancelled.is_set():
            raise Cancelled(self.reason or "investigation cancelled")


class KillSwitch:
    def __init__(self, load: Callable[[], str | None] | None = None, save: Callable[[str | None], None] | None = None):
        self._load = load
        self._save = save
        self._engaged = False
        self._reason = ""
        raw = load() if load else None
        if raw:
            state = json.loads(raw)
            self._engaged, self._reason = bool(state.get("engaged")), state.get("reason", "")
        self._runs: dict[str, tuple[RunControl, asyncio.Task]] = {}

    # A persisted switch re-reads the stored state on every query, so STOP ALL pressed in another process (the
    # server vs. a CLI command) is seen at this process's next check: before every stage, action and side effect.
    # Runs here are not cancelled from inside a check; they stop by raising Cancelled at that check.
    def _refresh(self) -> None:
        if not (self._load and self._save):
            return                                   # in-memory switch: exactly the old behaviour
        try:
            raw = self._load()
            state = json.loads(raw) if raw else {}
            engaged, reason = bool(state.get("engaged")), str(state.get("reason") or "")
        except Exception:
            return                                   # transient read error: keep the last known state, never raise
        self._engaged, self._reason = engaged, reason

    @property
    def engaged(self) -> bool:
        self._refresh()
        return self._engaged

    @engaged.setter
    def engaged(self, value: bool) -> None:
        self._engaged = value

    @property
    def reason(self) -> str:
        self._refresh()
        return self._reason

    @reason.setter
    def reason(self, value: str) -> None:
        self._reason = value

    def _persist(self) -> None:
        if self._save:
            self._save(json.dumps({"engaged": self._engaged, "reason": self._reason}))

    def register(self, ctl: RunControl, task: asyncio.Task) -> None:
        self._runs[ctl.investigation_id] = (ctl, task)
        task.add_done_callback(lambda _t, i=ctl.investigation_id: self._runs.pop(i, None))

    def active(self) -> list[str]:
        return list(self._runs)

    def cancel(self, investigation_id: str, reason: str) -> bool:
        entry = self._runs.get(investigation_id)
        if not entry:
            return False
        ctl, task = entry
        ctl.reason = reason
        ctl.cancelled.set()
        task.cancel(reason)
        return True

    def kill_all(self, reason: str) -> list[str]:
        self.engaged = True
        self.reason = reason or "kill switch"
        self._persist()
        killed = []
        for inv_id, (ctl, task) in list(self._runs.items()):
            ctl.reason = self._reason
            ctl.cancelled.set()
            task.cancel(self._reason)
            killed.append(inv_id)
        return killed

    def reset(self) -> None:
        self.engaged = False
        self.reason = ""
        self._persist()
