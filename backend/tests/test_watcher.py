"""Regulation watcher: a real event. The Second Order (S.O. 5624(E), 13 Oct 2026) deferred aluminium beverage cans to
1 Apr 2027. A shipment held under the original order becomes a release candidate, and a human releases it."""
from __future__ import annotations

import hashlib
import json
import shutil
from datetime import date

from qcogate.inbox import parse_eml
from qcogate.samples import build_email

AS_OF = date(2026, 11, 28)


def _stage_second_order(settings, tmp_path, *, verified: bool, url: str | None = None) -> dict:
    src = settings.regulatory_dir / "qcos" / "so5624e_2026_second_order.json"
    staged = tmp_path / "staged.json"
    shutil.move(src, staged)
    rec = json.loads(staged.read_text(encoding="utf-8"))
    sources_dir = settings.regulatory_dir / "sources"
    sources_dir.mkdir(parents=True, exist_ok=True)
    blob = b"%PDF-1.7 stand-in for the Gazette PDF used in tests"
    (sources_dir / "gazette.pdf").write_bytes(blob)
    sha = hashlib.sha256(blob).hexdigest()
    rec["sources"][0]["sha256"] = sha if verified else "0" * 64
    if url:
        rec["sources"][0]["url"] = url
    from qcogate.watcher import rule_fingerprint
    (settings.regulatory_dir / "trusted_sources.json").write_text(json.dumps(
        {sha: {"so_number": rec["so_number"], "rule_fingerprint": rule_fingerprint(rec)}}), encoding="utf-8")
    return rec


async def _hold_cans_under_original_order(make_app):
    app = make_app({})
    raw, truth = build_email("cans")
    app.investigator.llm.truth.update(truth)
    first = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(first)
    assert app.db.one("SELECT outcome FROM investigations WHERE id=?", (first,))["outcome"] == "NON_COMPLIANT"
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1187'")["status"] == "ON_HOLD"
    return app, first


async def test_second_order_turns_held_cans_into_release_candidate(make_app, settings, tmp_path):
    rec = _stage_second_order(settings, tmp_path, verified=True)
    app, first = await _hold_cans_under_original_order(make_app)
    calls_before = app.investigator.llm.calls
    (app.watcher.incoming / "so5624e_2026_second_order.json").write_text(json.dumps(rec), encoding="utf-8")

    started = await app.watcher.poll_once(as_of=AS_OF)
    assert len(started) == 1
    await app.investigator.wait(started[0])
    inv = app.db.one("SELECT * FROM investigations WHERE id=?", (started[0],))
    assert inv["trigger"] == "REGULATION_CHANGE" and inv["reuse_from"] == first
    assert inv["outcome"] == "COMPLIANT"
    assert json.loads(inv["result_json"])["lines"][0]["status"] == "NOT_YET_MANDATORY"
    assert app.investigator.llm.calls == calls_before                      # no LLM call: grounded extractions reused
    task = app.db.one("SELECT title FROM broker_tasks WHERE investigation_id=?", (started[0],))
    assert task and task["title"].startswith("Release candidate")
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1187'")["status"] == "ON_HOLD"  # only a human releases
    events = {e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events")}
    assert {"REGULATION_ADDED", "REEVALUATION_SCHEDULED", "EXTRACTION_REUSED"} <= events
    assert app.audit.verify().ok


async def test_unverified_source_fails_closed(make_app, settings, tmp_path):
    rec = _stage_second_order(settings, tmp_path, verified=False)
    app, _ = await _hold_cans_under_original_order(make_app)
    (app.watcher.incoming / "so5624e.json").write_text(json.dumps(rec), encoding="utf-8")
    started = await app.watcher.poll_once(as_of=AS_OF)
    await app.investigator.wait(started[0])
    inv = app.db.one("SELECT outcome FROM investigations WHERE id=?", (started[0],))
    assert inv["outcome"] == "NEEDS_REVIEW"
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (started[0],))}
    assert "REGULATION_NOT_PRIMARY_VERIFIED" in codes
    assert not app.db.query("SELECT * FROM broker_tasks WHERE title LIKE 'Release candidate%'")


async def test_untrusted_source_domain_is_rejected(make_app, settings, tmp_path):
    rec = _stage_second_order(settings, tmp_path, verified=True, url="https://gazette-mirror.example.com/277150.pdf")
    app, _ = await _hold_cans_under_original_order(make_app)
    (app.watcher.incoming / "fake.json").write_text(json.dumps(rec), encoding="utf-8")
    assert await app.watcher.poll_once(as_of=AS_OF) == []
    assert (app.watcher.rejected / "fake.json").is_file()
    assert not (settings.regulatory_dir / "qcos" / "fake.json").exists()
    ev = app.db.one("SELECT data FROM audit_events WHERE event_type='REGULATION_REJECTED'")
    assert "not an allowlisted government domain" in ev["data"]


def test_regulations_and_trap_runs_endpoints(settings, monkeypatch):
    import dataclasses
    from fastapi.testclient import TestClient
    from qcogate import api as api_mod
    from qcogate.app import build_app

    s = dataclasses.replace(settings, inbox_mode="off")
    monkeypatch.setattr(api_mod, "build_app", lambda: build_app(s))
    with TestClient(api_mod.api) as client:
        regs = client.get("/api/regulations").json()
        assert {r["so_number"] for r in regs} == {"S.O. 219(E)", "S.O. 5624(E)"}
        assert all("exemptions" not in r for r in regs)
        assert isinstance(client.get("/api/trap-runs").json(), list)
        assert client.post("/api/human/shipments/SHP-1142/release").status_code == 401   # no admin token
        r = client.post("/api/human/shipments/SHP-1142/release", headers={"X-Admin-Token": "test-admin"})
        assert r.status_code == 409   # hardened: only an ON_HOLD shipment can be released (see test_human_release.py)
        assert client.post("/api/kill?reason=x", headers={"Origin": "https://evil.example"}).status_code == 403
        k = client.post("/api/kill?reason=test").json()
        assert k["engaged"] is True and client.get("/api/health").json()["kill_switch_engaged"] is True
        assert "frame-ancestors 'none'" in client.get("/api/health").headers["content-security-policy"]


async def test_forged_record_citing_a_real_gazette_hash_is_not_verified(make_app, settings, tmp_path):
    rec = _stage_second_order(settings, tmp_path, verified=True)
    rec["products"][1]["implementation"]["GENERAL"] = "2030-01-01"     # tampered dates, genuine PDF hash
    app, _ = await _hold_cans_under_original_order(make_app)
    (app.watcher.incoming / "forged.json").write_text(json.dumps(rec), encoding="utf-8")
    started = await app.watcher.poll_once(as_of=AS_OF)
    await app.investigator.wait(started[0])
    assert app.db.one("SELECT outcome FROM investigations WHERE id=?", (started[0],))["outcome"] == "NEEDS_REVIEW"


async def test_malformed_and_hostile_files_never_wedge_the_watcher(make_app, settings, tmp_path):
    rec = _stage_second_order(settings, tmp_path, verified=True)
    app, _ = await _hold_cans_under_original_order(make_app)
    bad = {
        "a-list.json": "[1, 2, 3]",
        "b-extra-key.json": json.dumps({**rec, "qco_id": "X1", "evil": True}),
        "c-bad-types.json": json.dumps({**rec, "qco_id": "X2", "products": "nope"}),
        "d-url-trick.json": json.dumps({**rec, "qco_id": "X3", "sources": [{**rec["sources"][0],
                                         "url": "https://evil.example?.bis.gov.in/x.pdf"}]}),
        "e-userinfo.json": json.dumps({**rec, "qco_id": "X4", "sources": [{**rec["sources"][0],
                                        "url": "https://egazette.gov.in@evil.example/x.pdf"}]}),
        "f-not-json.json": "{oops",
    }
    for name, body in bad.items():
        (app.watcher.incoming / name).write_text(body, encoding="utf-8")
    (app.watcher.incoming / "z-good.json").write_text(json.dumps(rec), encoding="utf-8")   # sorts last
    started = await app.watcher.poll_once(as_of=AS_OF)
    assert len(started) == 1                                   # the good file is still processed
    for name in bad:
        assert (app.watcher.rejected / name).is_file(), name
    app.investigator.reload_regulations()                      # registry still loads
    assert {r.qco_id for r in app.investigator.records} == {"SO219E-2026", "SO5624E-2026"}


async def test_kill_switch_keeps_reevaluations_pending(make_app, settings, tmp_path):
    rec = _stage_second_order(settings, tmp_path, verified=True)
    app, _ = await _hold_cans_under_original_order(make_app)
    (app.watcher.incoming / "so.json").write_text(json.dumps(rec), encoding="utf-8")
    app.watcher._process(app.watcher.incoming / "so.json", AS_OF)       # registry updated, work queued
    app.killswitch.kill_all("STOP")
    assert await app.watcher.poll_once(as_of=AS_OF) == []
    assert len(app.watcher._pending()) == 1                     # not lost
    app.killswitch.reset()
    started = await app.watcher.poll_once(as_of=AS_OF)
    assert len(started) == 1 and app.watcher._pending() == []
