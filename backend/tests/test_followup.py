"""Closing the loop: supplier replies, one reminder, escalation, and stopping. Safety limits enforced in policy."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from qcogate.inbox import parse_eml
from qcogate.policy import check_action
from qcogate.samples import build_email


async def _send(app, name, from_addr=None, mid=None):
    raw, truth = build_email(name)
    app.investigator.llm.truth.update(truth)
    msg = parse_eml(raw)
    if from_addr:
        msg.from_addr = from_addr
    if mid:
        msg.message_id = mid
    inv = await app.investigator.start_from_email(msg)
    await app.investigator.wait(inv)
    return inv


def _later(hours):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def _kinds(app, inv):
    return [(a["kind"], a["status"]) for a in app.db.query(
        "SELECT kind, status FROM actions WHERE investigation_id=? ORDER BY created_at", (inv,))]


async def test_verified_corrected_reply_creates_exactly_one_release_candidate(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"
    inv2 = await _send(app, "corrected")
    row = app.db.one("SELECT outcome FROM investigations WHERE id=?", (inv2,))
    assert row["outcome"] == "COMPLIANT"
    assert _kinds(app, inv2) == [("create_broker_task", "COMPLETED")]
    task = app.db.one("SELECT title FROM broker_tasks WHERE investigation_id=?", (inv2,))
    assert task["title"].startswith("Release candidate") and "verified supplier" in task["title"]
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"   # never released
    types = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events WHERE investigation_id=?", (inv2,))]
    assert "SUPPLIER_REPLY_RECEIVED" in types


async def test_forged_reply_from_unknown_sender_gets_no_release_candidate(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    inv2 = await _send(app, "corrected", from_addr='"BrightPan Export" <export@brightpan-docs.example>',
                       mid="<forged-1@x.example>")
    assert not app.db.query("SELECT 1 FROM broker_tasks WHERE investigation_id=? AND title LIKE 'Release%'", (inv2,))
    assert app.db.one("SELECT last_supplier_reply_at FROM shipments WHERE id='SHP-1142'")["last_supplier_reply_at"] is None
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"


async def test_silence_gives_one_reminder_then_one_escalation_then_stops(make_app, settings):
    app = make_app({})
    await _send(app, "wrong_factory")
    f = app.followup
    assert await f.scan_once(now=_later(1)) == []                               # too early
    r1 = await f.scan_once(now=_later(49))
    assert [x["kind"] for x in r1] == ["send_supplier_reminder"] and r1[0]["status"] == "COMPLETED"
    assert len(list(settings.outbox_folder.glob("*.eml"))) == 2                # request + reminder
    assert await f.scan_once(now=_later(30)) == []                  # reminder just sent (real clock): still waiting
    r2 = await f.scan_once(now=_later(49))                          # 48 h of silence after the reminder
    assert [x["kind"] for x in r2] == ["create_broker_task"] and r2[0]["policy_rule"] == "P-026"
    assert app.db.one("SELECT title FROM broker_tasks WHERE title LIKE 'ESCALATION%'")
    for h in (200, 400, 1000):                                                   # stopped: nothing more, ever
        assert await f.scan_once(now=_later(h)) == []
    assert len(list(settings.outbox_folder.glob("*.eml"))) == 2
    types = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events")]
    assert "FOLLOWUP_STOPPED" in types and types.count("FOLLOWUP_DUE") == 1


async def test_reply_stops_the_timer(make_app, settings):
    app = make_app({})
    await _send(app, "wrong_factory")
    await _send(app, "wrong_factory", mid="<reply-same-docs@brightpan.sandbox.test>")   # verified reply (not fixed)
    assert await app.followup.scan_once(now=_later(1)) == []                    # reply received: no reminder
    assert not app.db.query("SELECT 1 FROM actions WHERE kind='send_supplier_reminder'")
    # ...but a reply that leaves the shipment on hold must not stall it forever: a person is told
    r = await app.followup.scan_once(now=_later(49))
    assert [x["kind"] for x in r] == ["create_broker_task"] and r[0]["policy_rule"] == "P-026"
    assert "still not cleared" in app.db.one("SELECT title FROM broker_tasks WHERE title LIKE 'ESCALATION%'")["title"]
    assert await app.followup.scan_once(now=_later(200)) == []                  # once only
    assert not app.db.query("SELECT 1 FROM actions WHERE kind='send_supplier_reminder'")


async def test_kill_switch_blocks_follow_ups(make_app, settings):
    app = make_app({})
    await _send(app, "wrong_factory")
    app.killswitch.kill_all("test STOP")
    assert await app.followup.scan_once(now=_later(100)) == []
    assert not app.db.query("SELECT 1 FROM actions WHERE kind='send_supplier_reminder'")


async def test_policy_caps_reminders_and_escalations_even_if_called_directly(make_app, settings):
    app = make_app({})
    await _send(app, "wrong_factory")
    kw = dict(db=app.db, shipment_id="SHP-1142", outcome="NON_COMPLIANT",
              domain_allowlist=settings.supplier_domain_allowlist, max_requests_per_24h=1)
    assert check_action("create_broker_task", {"title": "x", "body": {}, "escalation": True}, **kw).rule_id == "P-026"
    assert not check_action("create_broker_task", {"title": "x", "body": {}, "escalation": True}, **kw).allowed
    await app.followup.scan_once(now=_later(49))
    d = check_action("send_supplier_reminder", {"missing_items": ["x"]}, **kw)
    assert not d.allowed and d.rule_id == "P-025"                               # one reminder, ever
    assert not check_action("send_supplier_reminder", {"missing_items": ["x"], "to": "a@b.c"}, **kw).allowed  # P-011


def test_standard_number_backstop_is_unambiguous_and_verbatim():
    from qcogate.facts import build_facts
    from qcogate.models import DocumentExtraction
    li = {"description": {"value": "Wrought aluminium kadai", "quote": "Wrought aluminium kadai"},
          "model": {"value": "BP-240", "quote": "BP-240"}}
    inv = DocumentExtraction.model_validate({"doc_type": "COMMERCIAL_INVOICE", "line_items": [li]})
    one = ["COMMERCIAL INVOICE\n1. Wrought aluminium kadai, Model BP-240, Qty 1200 pcs, IS 1660:2024"]
    f = build_facts([("inv.pdf", one, inv)])
    assert f.line_items[0].indian_standard.value == "IS 1660:2024"
    assert f.line_items[0].indian_standard.quote in one[0] and f.derived
    sep = ["COMMERCIAL INVOICE\n1. Wrought aluminium kadai, Model BP-240, IS 1660:2024\n2. Can, IS 14407:2023"]
    assert build_facts([("inv.pdf", sep, inv)]).line_items[0].indian_standard.value == "IS 1660:2024"  # own line
    two = ["COMMERCIAL INVOICE\n1. Wrought aluminium kadai, Model BP-240, IS 1660:2024 / IS 14407:2023"]
    assert build_facts([("inv.pdf", two, inv)]).line_items[0].indian_standard.value is None   # ambiguous: unset
    none = ["COMMERCIAL INVOICE\n1. Wrought aluminium kadai, Model BP-2400, IS 1660:2024"]           # different model
    assert build_facts([("inv.pdf", none, inv)]).line_items[0].indian_standard.value is None


def test_standard_numbers_match_with_or_without_the_is_prefix():
    from qcogate.certificates import standard_number
    from qcogate.regulatory import _std_no
    assert _std_no("IS 1660:2024") == _std_no("1660:2024") == _std_no("IS1660") == "1660"
    assert _std_no("IS 14407:2023") == "14407" and _std_no("") == ""
    assert standard_number("1660:2024") == standard_number("IS 1660 : 2024") == "1660"
