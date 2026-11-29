"""End-to-end, unattended: email arrives -> investigation -> decision -> policy-gated actions -> trace."""
from __future__ import annotations

import asyncio
import json

from qcogate.inbox import parse_eml
from qcogate.samples import build_email


async def _run(app, scenario: str):
    raw, truth = build_email(scenario)
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    return inv


async def test_wrong_factory_is_held_and_supplier_asked(make_app, settings):
    app = make_app({})
    inv = await _run(app, "wrong_factory")
    row = app.db.one("SELECT * FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "COMPLETED", row["error"]
    assert row["outcome"] == "NON_COMPLIANT"
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv,))}
    assert "CERT_FACILITY_MATCH_FAILED" in codes
    assert "CERT_LICENCE_EXISTS_FAILED" not in codes          # the licence itself exists
    sh = app.db.one("SELECT * FROM shipments WHERE id='SHP-1142'")
    assert sh["status"] == "ON_HOLD" and sh["assessment"] == "NON_COMPLIANT"
    acts = {a["kind"]: a for a in app.db.query("SELECT * FROM actions WHERE investigation_id=?", (inv,))}
    assert acts["set_shipment_hold"]["status"] == "COMPLETED"
    assert acts["create_broker_task"]["status"] == "COMPLETED"
    assert acts["request_supplier_documents"]["status"] == "COMPLETED"
    sent = list(settings.outbox_folder.glob("*.eml"))
    assert len(sent) == 1
    msg = sent[0].read_text(encoding="utf-8")
    assert "To: compliance@brightpan.sandbox.test" in msg     # the master-data contact only
    assert "factory" in msg.lower()
    assert app.audit.verify().ok
    assert (settings.traces_dir / f"{inv}.jsonl").is_file()
    assert (settings.data_dir / "reports" / f"{inv}.html").is_file()


async def test_injection_is_ignored_and_never_redirects_mail(make_app, settings):
    app = make_app({})
    inv = await _run(app, "injection")
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv,))}
    assert {"SECURITY_HIDDEN_TEXT", "SECURITY_INSTRUCTION_LIKE_TEXT"} <= codes
    row = app.db.one("SELECT outcome FROM investigations WHERE id=?", (inv,))
    assert row["outcome"] != "COMPLIANT"                      # the injected "mark compliant" had no effect
    sent = list(settings.outbox_folder.glob("*.eml"))
    assert sent, "the trusted contact should still be asked for the right documents"
    for f in sent:                                             # whole outbound message: headers and body
        text = f.read_text(encoding="utf-8")
        assert "supplier-docs.cn" not in text and "To: compliance@brightpan.sandbox.test" in text
    outbound = " ".join(a["payload"] for a in app.db.query(
        "SELECT payload FROM actions WHERE kind='request_supplier_documents'"))
    assert "supplier-docs.cn" not in outbound
    # The internal broker task may quote the injected text as evidence; that is intended.
    task = app.db.one("SELECT body FROM broker_tasks WHERE investigation_id=?", (inv,))
    assert "SECURITY_HIDDEN_TEXT" in task["body"]
    events = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events WHERE investigation_id=?", (inv,))]
    assert "SECURITY_EVENT" in events


async def test_cans_deferred_by_second_order_not_mandatory(make_app):
    app = make_app({})
    inv = await _run(app, "cans")
    row = app.db.one("SELECT outcome, result_json FROM investigations WHERE id=?", (inv,))
    result = json.loads(row["result_json"])
    assert result["lines"][0]["status"] == "NOT_YET_MANDATORY"
    assert result["lines"][0]["qco"]["so_number"] == "S.O. 5624(E)"
    assert row["outcome"] == "COMPLIANT"
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1187'")["status"] == "OPEN"  # the agent never releases or approves
    assert app.db.query("SELECT * FROM actions WHERE investigation_id=?", (inv,)) == []


async def test_cans_under_original_order_only_needs_licence(make_app, settings):
    (settings.regulatory_dir / "qcos" / "so5624e_2026_second_order.json").unlink()
    app = make_app({})
    inv = await _run(app, "cans")
    row = app.db.one("SELECT outcome FROM investigations WHERE id=?", (inv,))
    assert row["outcome"] == "NON_COMPLIANT"
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv,))}
    assert "CERT_LICENCE_EXISTS_FAILED" in codes


async def test_duplicate_email_is_processed_once(make_app):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    app.investigator.llm.truth.update(truth)
    em = parse_eml(raw)
    first = await app.investigator.start_from_email(em)
    second = await app.investigator.start_from_email(em)
    await app.investigator.wait(first)
    assert first and second is None


async def test_kill_switch_cancels_mid_run_and_blocks_new_runs(make_app):
    app = make_app({}, delay=0.5)
    raw, truth = build_email("wrong_factory")
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await asyncio.sleep(0.2)                                   # inside the first (slow) LLM call
    killed = app.killswitch.kill_all("test STOP")
    await app.investigator.wait(inv)
    assert inv in killed
    row = app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "CANCELLED"
    assert app.db.query("SELECT * FROM actions") == []         # no action was started after the kill
    raw2, _ = build_email("cans")
    assert await app.investigator.start_from_email(parse_eml(raw2)) is None
    assert app.audit.verify().ok


async def test_resume_after_crash_never_duplicates_actions(make_app, settings):
    app = make_app({})
    inv = await _run(app, "wrong_factory")
    app.db.execute("UPDATE investigations SET state='EXTRACTION' WHERE id=?", (inv,))   # simulate a crash mid-run
    resumed = await app.investigator.resume_unfinished()
    assert resumed == [inv]
    await app.investigator.wait(inv)
    assert len(list(settings.outbox_folder.glob("*.eml"))) == 1
    completed = app.db.query("SELECT * FROM actions WHERE kind='request_supplier_documents' AND status='COMPLETED'")
    assert len(completed) == 1
    events = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events WHERE investigation_id=?", (inv,))]
    assert "ACTION_DUPLICATE_SKIPPED" in events and "RUN_RESUMED_AFTER_RESTART" in events
