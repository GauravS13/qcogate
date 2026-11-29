"""Date-driven triggers: a QCO date is reached, or a licence is about to expire / has expired. No new input, no LLM."""
from __future__ import annotations

import json
from datetime import date

from qcogate.inbox import parse_eml
from qcogate.samples import build_email


async def _send(app, name):
    raw, truth = build_email(name)
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    return inv


async def _finish(app, ids):
    for i in ids:
        if i.startswith("INV-"):
            await app.investigator.wait(i)


def _events(app, inv=None):
    q, a = ("SELECT event_type, data FROM audit_events WHERE investigation_id=?", (inv,)) if inv else \
        ("SELECT event_type, data FROM audit_events", ())
    return app.db.query(q, a)


async def test_qco_date_reached_reevaluates_cans_without_llm(make_app):
    app = make_app({})
    first = await _send(app, "cans")
    assert app.db.one("SELECT outcome FROM investigations WHERE id=?", (first,))["outcome"] == "COMPLIANT"
    calls = app.investigator.llm.calls
    assert await app.datewatch.scan_once(date(2027, 3, 31)) == []                  # day before: nothing
    fired = await app.datewatch.scan_once(date(2027, 4, 1))
    assert len(fired) == 1 and fired[0].startswith("INV-")
    await _finish(app, fired)
    assert app.investigator.llm.calls == calls                                      # stored extractions, no LLM
    row = app.db.one("SELECT trigger, state, outcome, evaluated_as_of, reuse_from FROM investigations WHERE id=?",
                     (fired[0],))
    assert row["trigger"] == "DATE_REACHED" and row["state"] == "COMPLETED" and row["reuse_from"] == first
    assert row["evaluated_as_of"] == "2027-04-01"
    assert row["outcome"] in ("NON_COMPLIANT", "NEEDS_REVIEW")
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1187'")["status"] == "ON_HOLD"
    kinds = {a["kind"] for a in app.db.query("SELECT kind FROM actions WHERE investigation_id=?", (fired[0],))}
    assert "set_shipment_hold" in kinds and "create_broker_task" in kinds
    ev = [e for e in _events(app, fired[0]) if e["event_type"] == "DATE_TRIGGER"]
    assert len(ev) == 1
    p = json.loads(ev[0]["data"])
    assert p["kind"] == "qco_effective" and p["qco_id"] == "SO5624E-2026" and p["shipment_id"] == "SHP-1187"
    assert p["product"] == "AL_BEVERAGE_CANS" and p["date"] == "2027-04-01"
    assert app.audit.verify().ok


async def test_second_scan_does_not_refire(make_app):
    app = make_app({})
    await _send(app, "cans")
    fired = await app.datewatch.scan_once(date(2027, 4, 1))
    await _finish(app, fired)
    n = app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"]
    assert await app.datewatch.scan_once(date(2027, 4, 2)) == []
    assert await app.datewatch.scan_once(date(2027, 4, 1)) == []
    assert app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"] == n
    # persisted: a fresh watcher on the same database does not re-fire either
    from qcogate.datewatch import DateWatcher
    w2 = DateWatcher(app.settings, app.db, app.audit, app.investigator, app.killswitch)
    assert await w2.scan_once(date(2027, 4, 3)) == []


async def test_kill_switch_blocks_date_triggers_and_they_fire_after_reset(make_app):
    app = make_app({})
    await _send(app, "cans")
    app.killswitch.kill_all("test STOP")
    assert await app.datewatch.scan_once(date(2027, 4, 1)) == []
    assert app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"] == 1
    assert not [e for e in _events(app) if e["event_type"] == "DATE_TRIGGER"]
    app.killswitch.reset()
    fired = await app.datewatch.scan_once(date(2027, 4, 1))
    await _finish(app, fired)
    assert len(fired) == 1                                                          # nothing was lost


async def test_licence_expiry_warning_once_then_reevaluation_after_expiry(make_app):
    app = make_app({})
    first = await _send(app, "wrong_factory")           # licence DEMO-CML-4100012345 valid until 2028-01-31
    assert await app.datewatch.scan_once(date(2027, 12, 1)) == []                   # 61 days out: too early
    r = await app.datewatch.scan_once(date(2028, 1, 10))
    assert len(r) == 1 and r[0].startswith("TASK: Licence DEMO-CML-4100012345 expires on 2028-01-31")
    tasks = app.db.query("SELECT title FROM broker_tasks WHERE title LIKE 'Licence %'")
    assert len(tasks) == 1
    assert await app.datewatch.scan_once(date(2028, 1, 10)) == []                   # repeat: no new task
    assert await app.datewatch.scan_once(date(2028, 1, 31)) == []                   # still valid on the last day
    assert len(app.db.query("SELECT 1 FROM broker_tasks WHERE title LIKE 'Licence %'")) == 1
    calls = app.investigator.llm.calls
    fired = await app.datewatch.scan_once(date(2028, 2, 1))
    assert len(fired) == 1 and fired[0].startswith("INV-")
    await _finish(app, fired)
    assert app.investigator.llm.calls == calls
    row = app.db.one("SELECT trigger, outcome, evaluated_as_of FROM investigations WHERE id=?", (fired[0],))
    assert row["trigger"] == "DATE_REACHED" and row["outcome"] == "NON_COMPLIANT" and row["evaluated_as_of"] == "2028-02-01"
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (fired[0],))}
    assert "CERT_VALID_ON_DATE_FAILED" in codes
    kinds = [json.loads(e["data"])["kind"] for e in _events(app) if e["event_type"] == "DATE_TRIGGER"]
    assert kinds.count("licence_expiring") == 1 and kinds.count("licence_expired") == 1
    assert await app.datewatch.scan_once(date(2028, 2, 5)) == []
    assert first


async def test_nothing_fires_before_any_date(make_app):
    app = make_app({})
    await _send(app, "cans")
    await _send(app, "wrong_factory")
    n = app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"]
    t = app.db.one("SELECT COUNT(*) AS n FROM broker_tasks")["n"]
    assert await app.datewatch.scan_once(date(2026, 11, 29)) == []
    assert await app.datewatch.scan_once() == []                                     # pinned as_of 2026-11-28
    assert app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"] == n
    assert app.db.one("SELECT COUNT(*) AS n FROM broker_tasks")["n"] == t
