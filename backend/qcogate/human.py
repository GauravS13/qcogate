"""Human-only release of a held shipment. Called only from the admin-token endpoint; the agent has no path here
(policy.HUMAN_ONLY contains release_hold, so the ActionExecutor denies it with P-002).

The release, the closing of release-candidate tasks and the HUMAN_RELEASED_SHIPMENT audit event commit in ONE
database transaction: a shipment can never be released without its audit record, and two concurrent releases
cannot both succeed (the status change is conditional on ON_HOLD)."""
from __future__ import annotations

from fastapi import HTTPException

from .db import TERMINAL_STATES, utcnow

MIN_NOTE, MAX_NOTE = 3, 500


def release_shipment(app, shipment_id: str, note: str, reviewer: str | None = None, override: bool = False) -> dict:
    db = app.db
    note = (note or "").strip()
    with db.transaction() as conn:
        ship = conn.execute("SELECT id, status FROM shipments WHERE id=?", (shipment_id,)).fetchone()
        if not ship:
            raise HTTPException(404, f"unknown shipment {shipment_id}")
        if ship["status"] != "ON_HOLD":
            raise HTTPException(409, "not on hold: nothing to release")
        if len(note) < MIN_NOTE or len(note) > MAX_NOTE:
            raise HTTPException(400, f"a note of {MIN_NOTE}-{MAX_NOTE} characters explaining the decision is required")
        # A check that is still running (or waiting for the LLM) may be about to change the picture: decide on the
        # finished result only once nothing newer is in flight.
        running = conn.execute(
            "SELECT id, state FROM investigations WHERE shipment_id=? AND state NOT IN (%s) ORDER BY started_at DESC "
            "LIMIT 1" % ",".join("?" * len(TERMINAL_STATES)), (shipment_id, *sorted(TERMINAL_STATES))).fetchone()
        if running:
            raise HTTPException(409, f"investigation {running['id']} is still {running['state']}; "
                                     "wait for it to finish before releasing")
        done = conn.execute("SELECT id, outcome FROM investigations WHERE shipment_id=? AND state='COMPLETED' "
                            "ORDER BY started_at DESC, rowid DESC LIMIT 1", (shipment_id,)).fetchone()
        latest = done["outcome"] if done else None
        if latest != "COMPLIANT" and not override:
            raise HTTPException(409, f"latest assessment is {latest or 'UNKNOWN'}; "
                                     "pass override=true to release anyway (recorded)")
        inv_id = done["id"] if done else None
        cur = conn.execute("UPDATE shipments SET status='RELEASED', hold_reason=NULL, updated_at=? "
                           "WHERE id=? AND status='ON_HOLD'", (utcnow(), shipment_id))
        if cur.rowcount != 1:                       # someone else released or changed it a moment ago
            raise HTTPException(409, "not on hold: nothing to release")
        tasks = [r["id"] for r in conn.execute(
            "SELECT id FROM broker_tasks WHERE shipment_id=? AND status='OPEN' AND title LIKE 'Release candidate%'",
            (shipment_id,)).fetchall()]
        for t in tasks:
            conn.execute("UPDATE broker_tasks SET status='DONE' WHERE id=?", (t,))
        data = {"shipment_id": shipment_id, "note": note, "override": bool(override), "latest_assessment": latest,
                "release_candidate_task": tasks[0] if tasks else None,
                "kill_switch_engaged": bool(app.killswitch.engaged)}   # the switch stops the agent, not a person
        if reviewer:
            data["reviewer"] = reviewer[:100]
        event = app.audit.append_in(conn, "HUMAN_RELEASED_SHIPMENT", data, actor="HUMAN_ADMIN",
                                    investigation_id=inv_id)
    app.audit.publish(event)
    if inv_id:
        try:                                         # the release is committed and audited; a trace file is a copy
            app.audit.export_trace(inv_id, app.settings.traces_dir)
        except Exception:
            pass
    return {"released": shipment_id, "override": bool(override), "latest_assessment": latest, "investigation_id": inv_id,
            "closed_tasks": tasks}
