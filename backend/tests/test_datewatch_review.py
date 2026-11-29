"""Regression tests for the adversarial review of the date watcher."""
from __future__ import annotations

import asyncio
from datetime import date

from qcogate.inbox import parse_eml
from qcogate.samples import build_email


async def _send(app, name):
    raw, truth = build_email(name)
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    return inv


def _date_runs(app):
    return app.db.query("SELECT id FROM investigations WHERE trigger='DATE_REACHED'")


async def _settle(app):
    for r in _date_runs(app):
        await app.investigator.wait(r["id"])


async def test_several_due_triggers_give_one_reevaluation_per_shipment(make_app, monkeypatch):
    app = make_app({})
    await _send(app, "cans")
    real = app.datewatch._qco_products
    # pretend the shipment matched two QCO products that both became mandatory on the same day
    monkeypatch.setattr(app.datewatch, "_qco_products",
                        lambda result: real(result) + [("SO-TEST", "second_product", date(2027, 4, 1))])
    fired = await app.datewatch.scan_once(date(2027, 4, 1))
    await _settle(app)
    assert len([f for f in fired if f.startswith("INV-")]) == 1 and len(_date_runs(app)) == 1
    assert await app.datewatch.scan_once(date(2027, 4, 2)) == []


async def test_concurrent_scans_fire_once(make_app):
    app = make_app({})
    await _send(app, "cans")
    from qcogate.datewatch import DateWatcher
    other = DateWatcher(app.settings, app.db, app.audit, app.investigator, app.killswitch)   # e.g. the CLI process
    a, b = await asyncio.gather(app.datewatch.scan_once(date(2027, 4, 1)), other.scan_once(date(2027, 4, 1)))
    await _settle(app)
    assert len(a) + len(b) == 1 and len(_date_runs(app)) == 1


async def test_a_failed_start_releases_the_claim_so_the_next_scan_retries(make_app, monkeypatch):
    app = make_app({})
    await _send(app, "cans")
    orig = app.investigator.start_reevaluation

    async def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(app.investigator, "start_reevaluation", boom)
    assert await app.datewatch.scan_once(date(2027, 4, 1)) == []
    assert not app.db.query("SELECT 1 FROM kv WHERE key LIKE 'datewatch:qco_effective%'")
    monkeypatch.setattr(app.investigator, "start_reevaluation", orig)
    fired = await app.datewatch.scan_once(date(2027, 4, 1))
    await _settle(app)
    assert len(fired) == 1


async def test_dry_run_acts_on_nothing_and_records_nothing(make_app):
    app = make_app({})
    await _send(app, "cans")
    n_kv = app.db.one("SELECT COUNT(*) AS n FROM kv")["n"]
    out = await app.datewatch.scan_once(date(2027, 4, 1), dry_run=True)
    assert out and out[0].startswith("WOULD re-evaluate")
    assert not _date_runs(app) and app.db.one("SELECT COUNT(*) AS n FROM kv")["n"] == n_kv
    fired = await app.datewatch.scan_once(date(2027, 4, 1))                     # the real scan still fires
    await _settle(app)
    assert len(fired) == 1


async def test_pinned_evaluation_date_is_persisted_and_memory_freed(make_app):
    app = make_app({})
    await _send(app, "cans")
    app.investigator.as_of_override = None                                      # only the pinned date may apply
    fired = await app.datewatch.scan_once(date(2027, 4, 1))
    await _settle(app)
    row = app.db.one("SELECT as_of, evaluated_as_of FROM investigations WHERE id=?", (fired[0],))
    assert row["as_of"] == "2027-04-01" and row["evaluated_as_of"] == "2027-04-01"
    assert fired[0] not in app.investigator.as_of_by_inv


def test_cli_refuses_future_dates_for_real_actions(capsys):
    from qcogate.cli import main
    assert main(["date-watch-once", "--as-of", "2099-01-01", "--apply"]) == 2
    assert "Refusing" in capsys.readouterr().err
