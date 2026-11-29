"""Regression tests for the Sonnet code review of Checkpoint 1 (2026-11-28)."""
from __future__ import annotations

from email import message_from_bytes, policy

from qcogate.app import build_app, poll_once
from qcogate.certificates import model_covered, standard_number
from qcogate.control import RunControl
from qcogate.grounding import ground
from qcogate.inbox import FolderInbox, parse_eml
from qcogate.models import Quoted
from qcogate.samples import build_email, write_email


def _spoofed(raw: bytes) -> bytes:
    msg = message_from_bytes(raw, policy=policy.default)
    del msg["From"]
    msg["From"] = '"export@brightpan.sandbox.test" <attacker@evil.example>'   # known domain only in display name
    return bytes(msg)


async def test_display_name_spoof_is_unrecognized_and_cannot_target_shipment(make_app, settings):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(_spoofed(raw)))
    await app.investigator.wait(inv)
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv,))}
    assert "SENDER_UNRECOGNIZED" in codes
    kinds = {a["kind"] for a in app.db.query("SELECT kind FROM actions WHERE investigation_id=?", (inv,))}
    assert kinds == {"create_broker_task"}                    # no hold, no supplier email
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "OPEN"
    assert not list(settings.outbox_folder.glob("*.eml"))


async def test_cancelled_hold_is_retried_on_rerun(make_app):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    # simulate that the hold had been cancelled by a kill switch before taking effect
    app.db.execute("UPDATE actions SET status='CANCELLED' WHERE kind='set_shipment_hold'")
    app.db.execute("UPDATE shipments SET status='OPEN' WHERE id='SHP-1142'")
    app.db.execute("UPDATE investigations SET state='ACTIONS' WHERE id=?", (inv,))
    await app.investigator.resume_unfinished()
    await app.investigator.wait(inv)
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"
    hold = app.db.one("SELECT status FROM actions WHERE kind='set_shipment_hold'")
    assert hold["status"] == "COMPLETED"


async def test_released_shipment_is_reheld_on_new_evidence(make_app):
    app = make_app({})
    app.db.execute("UPDATE shipments SET status='RELEASED' WHERE id='SHP-1142'")
    raw, truth = build_email("wrong_factory")
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"


def test_kill_switch_persists_across_restart(settings):
    from qcogate.seed import seed  # noqa: F401
    a = build_app(settings)
    a.killswitch.kill_all("demo STOP")
    a.db.close()
    b = build_app(settings)
    assert b.killswitch.engaged and b.killswitch.reason == "demo STOP"
    b.db.close()


async def test_refused_email_is_not_acknowledged(make_app, settings):
    app = make_app({})
    write_email("wrong_factory", settings.inbox_folder)
    app.killswitch.kill_all("STOP")
    started = await poll_once(app, FolderInbox(settings.inbox_folder))
    assert started == []
    assert list(settings.inbox_folder.glob("*.eml"))           # still waiting in the inbox, not moved to processed


def test_model_and_standard_matching_are_exact():
    assert model_covered("BP-240", ["Wrought aluminium kadai BP-240"])
    assert not model_covered("A1", ["Model BA123 pan"])
    assert not model_covered("BP-24", ["Wrought aluminium kadai BP-240"])
    assert standard_number("IS 1660:2024") == "1660"
    assert standard_number("IS 2062") != standard_number("IS 2082")


def test_number_grounding_is_exact_and_label_aware():
    pages = ["Item 5, Qty 1234567 pcs"]
    g = ground("q", Quoted(value="1234567", quote="Item 5, Qty 1234567 pcs"), pages, "number")
    assert g.ok and g.value == "1234567"
    assert not ground("q", Quoted(value="1234568", quote="Item 5, Qty 1234567 pcs"), pages, "number").ok
    assert not ground("q", Quoted(value="5", quote="Item 5, Qty 1234567 pcs"), pages, "number").ok  # unlabelled number
    assert not ground("x", Quoted(value="---", quote="Item 5"), pages).ok                           # empty key


async def test_action_never_starts_after_kill(make_app):
    app = make_app({})
    ctl = RunControl("INV-x", app.killswitch)
    app.killswitch.kill_all("STOP")
    import pytest
    from qcogate.control import Cancelled
    with pytest.raises(Cancelled):
        await app.investigator.executor.execute("create_broker_task", ctl=ctl, shipment_id="SHP-1142",
                                                outcome="NEEDS_REVIEW", payload={"title": "t", "body": {}},
                                                idem_parts={"x": 1})
    assert app.db.query("SELECT * FROM actions") == []
