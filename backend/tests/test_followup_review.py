"""Regression tests for the adversarial review of the follow-up loop."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from qcogate.inbox import parse_eml
from qcogate.samples import build_email


def _later(hours):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


async def _send(app, name, **over):
    raw, truth = build_email(name)
    app.investigator.llm.truth.update(truth)
    msg = parse_eml(raw)
    for k, v in over.items():
        setattr(msg, k, v)
    inv = await app.investigator.start_from_email(msg)
    await app.investigator.wait(inv)
    return inv


async def test_outcome_unknown_reminder_still_escalates_once(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    await app.followup.scan_once(now=_later(49))
    app.db.execute("UPDATE actions SET status='OUTCOME_UNKNOWN' WHERE kind='send_supplier_reminder'")
    r = await app.followup.scan_once(now=_later(49))
    assert [x["kind"] for x in r] == ["create_broker_task"] and r[0]["status"] == "COMPLETED"
    assert await app.followup.scan_once(now=_later(300)) == []


async def test_blocked_reminder_escalates_instead_of_retrying_forever(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    await app.followup.scan_once(now=_later(49))
    app.db.execute("UPDATE actions SET status='BLOCKED', policy_reason='test block' WHERE kind='send_supplier_reminder'")
    n_before = app.db.one("SELECT COUNT(*) AS n FROM audit_events")["n"]
    r = await app.followup.scan_once(now=_later(49))
    assert [x["kind"] for x in r] == ["create_broker_task"]
    for h in (50, 60, 70):
        assert await app.followup.scan_once(now=_later(h)) == []
    assert app.db.one("SELECT COUNT(*) AS n FROM audit_events")["n"] - n_before < 15   # no audit flood


async def test_a_new_request_starts_a_fresh_cycle(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    await app.followup.scan_once(now=_later(49))                    # reminder for request 1
    await app.followup.scan_once(now=_later(49 + 49))               # escalate cycle 1
    # a later, separate document request (e.g. a day later) must get its own reminder, not an instant escalation
    old = app.db.one("SELECT * FROM actions WHERE kind='request_supplier_documents'")
    later = (datetime.now(timezone.utc) + timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    app.db.execute("INSERT INTO actions(id, investigation_id, shipment_id, kind, idem_key, status, payload, policy_rule, "
                   "policy_reason, created_at, updated_at) VALUES ('ACT-req2', ?, 'SHP-1142', "
                   "'request_supplier_documents', 'k-req2', 'COMPLETED', ?, 'P-020', 'test', ?, ?)",
                   (old["investigation_id"], old["payload"], later, later))
    r = await app.followup.scan_once(now=_later(60))
    assert [x["kind"] for x in r] == ["send_supplier_reminder"], r              # fresh cycle: one reminder first
    assert app.db.one("SELECT COUNT(*) AS n FROM broker_tasks WHERE title LIKE 'ESCALATION%'")["n"] == 1


async def test_failed_auth_reply_from_a_known_domain_is_not_trusted(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    inv2 = await _send(app, "corrected", message_id="<spoof-auth@x>",
                       auth_results="mx.importer.test; spf=fail smtp.mailfrom=brightpan.sandbox.test; dkim=none")
    assert not app.db.query("SELECT 1 FROM broker_tasks WHERE investigation_id=? AND title LIKE 'Release%'", (inv2,))
    assert app.db.one("SELECT last_supplier_reply_at FROM shipments WHERE id='SHP-1142'")["last_supplier_reply_at"] is None


def test_backstop_needs_the_model_on_the_same_line_when_other_models_share_the_page():
    from qcogate.facts import build_facts
    from qcogate.models import DocumentExtraction

    def li(model):
        return {"description": {"value": "item", "quote": "item"}, "model": {"value": model, "quote": model}}
    ex = DocumentExtraction.model_validate({"doc_type": "COMMERCIAL_INVOICE", "line_items": [li("AA-1"), li("BB-2")]})
    page = ["COMMERCIAL INVOICE\n1. item AA-1 qty 5\n2. item BB-2 qty 5, IS 9999:2020"]
    f = build_facts([("i.pdf", page, ex)])
    by = {x.model.value: x.indian_standard.value for x in f.line_items}
    assert by["AA-1"] is None and by["BB-2"] == "IS 9999:2020"


def test_standard_number_parsing_is_strict():
    from qcogate.grounding import standard_no
    assert standard_no("IS 1660:2024") == standard_no("1660:2024") == standard_no("IS-1660") == "1660"
    assert standard_no("2026 edition of IS 1660") == "1660"
    assert standard_no("this 5 is great") is None and standard_no("valid in 2024") is None


async def test_concurrent_insert_of_the_same_action_is_a_duplicate_not_a_crash(make_app):
    import sqlite3
    app = make_app({})
    await _send(app, "wrong_factory")
    ex = app.investigator.executor
    orig = ex.db.execute
    calls = {"n": 0}

    def racing(sql, args=()):
        if sql.startswith("INSERT INTO actions") and calls["n"] == 0:
            calls["n"] += 1
            raise sqlite3.IntegrityError("UNIQUE constraint failed: actions.idem_key")
        return orig(sql, args)
    ex.db.execute = racing
    r = await app.followup.scan_once(now=_later(49))
    ex.db.execute = orig
    assert r and r[0].get("duplicate") is True
