"""Human release: the agent can never release; a person can, with a reason, and overrides are explicit and recorded."""
from __future__ import annotations

import dataclasses
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from qcogate.human import release_shipment
from qcogate.inbox import parse_eml
from qcogate.policy import check_action
from qcogate.samples import build_email

H = {"X-Admin-Token": "test-admin"}


async def _send(app, name):
    raw, truth = build_email(name)
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    return inv


def _status(app):
    return app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"]


def _code(fn, *a, **k):
    with pytest.raises(HTTPException) as e:
        fn(*a, **k)
    return e.value.status_code, e.value.detail


@pytest.fixture
def client(settings, monkeypatch):
    from qcogate import api as api_mod
    from qcogate.app import build_app
    s = dataclasses.replace(settings, inbox_mode="off")
    monkeypatch.setattr(api_mod, "build_app", lambda: build_app(s))
    with TestClient(api_mod.api) as c:
        yield c


def test_endpoint_auth_and_origin(client):
    url = "/api/human/shipments/SHP-1142/release?note=looks+fine"
    assert client.post(url).status_code == 401
    assert client.post(url, headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.post(url, headers={**H, "Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/human/shipments/NOPE/release?note=abc", headers=H).status_code == 404
    assert client.post(url, headers=H).status_code == 409          # seeded shipment is not on hold


def test_unknown_and_not_on_hold(make_app):
    app = make_app({})
    assert _code(release_shipment, app, "NOPE", "a good reason")[0] == 404
    code, msg = _code(release_shipment, app, "SHP-1142", "a good reason")
    assert code == 409 and "not on hold" in msg


async def test_missing_note_and_noncompliant_needs_override(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    assert _status(app) == "ON_HOLD"
    for bad in ("", "  ", "ab", "x" * 501):
        assert _code(release_shipment, app, "SHP-1142", bad, override=True)[0] == 400
    code, msg = _code(release_shipment, app, "SHP-1142", "business says ok")
    assert code == 409 and "pass override=true to release anyway" in msg and "NON_COMPLIANT" in msg
    assert _status(app) == "ON_HOLD"
    out = release_shipment(app, "SHP-1142", "business says ok", override=True)
    assert out["override"] is True and _status(app) == "RELEASED"
    ev = app.db.one("SELECT investigation_id, actor, data FROM audit_events WHERE event_type='HUMAN_RELEASED_SHIPMENT'")
    d = json.loads(ev["data"])
    assert ev["actor"] == "HUMAN_ADMIN" and ev["investigation_id"] and d["override"] is True
    assert d["latest_assessment"] == "NON_COMPLIANT" and d["shipment_id"] == "SHP-1142" and d["note"] == "business says ok"


async def test_release_after_corrected_reply(make_app, settings):
    app = make_app({})
    await _send(app, "wrong_factory")
    inv2 = await _send(app, "corrected")
    task = app.db.one("SELECT id, status FROM broker_tasks WHERE title LIKE 'Release candidate%'")
    assert task["status"] == "OPEN" and _status(app) == "ON_HOLD"
    out = release_shipment(app, "SHP-1142", "verified corrected certificate")
    assert out["override"] is False and _status(app) == "RELEASED"
    assert app.db.one("SELECT hold_reason FROM shipments WHERE id='SHP-1142'")["hold_reason"] is None
    assert app.db.one("SELECT status FROM broker_tasks WHERE id=?", (task["id"],))["status"] == "DONE"
    ev = app.db.one("SELECT investigation_id, data FROM audit_events WHERE event_type='HUMAN_RELEASED_SHIPMENT'")
    assert ev["investigation_id"] == inv2 and json.loads(ev["data"])["release_candidate_task"] == task["id"]
    assert app.audit.verify().ok
    assert "HUMAN_RELEASED_SHIPMENT" in (settings.traces_dir / f"{inv2}.jsonl").read_text(encoding="utf-8")


async def test_escalation_tasks_are_not_closed(make_app):
    app = make_app({})
    await _send(app, "wrong_factory")
    inv = app.db.one("SELECT id FROM investigations")["id"]
    app.db.execute("INSERT INTO broker_tasks(id, shipment_id, investigation_id, title, body, status, created_at) "
                   "VALUES ('T-ESC','SHP-1142',?,'ESCALATION: no reply','{}','OPEN','2026-01-01')", (inv,))
    release_shipment(app, "SHP-1142", "approved by manager", override=True)
    assert app.db.one("SELECT status FROM broker_tasks WHERE id='T-ESC'")["status"] == "OPEN"


def test_agent_cannot_release(make_app):
    app = make_app({})
    d = check_action("release_hold", {}, db=app.db, shipment_id="SHP-1142", outcome="COMPLIANT",
                     domain_allowlist=(), max_requests_per_24h=3)
    assert not d.allowed and d.rule_id == "P-002" and d.security_event


# ---- adversarial review regressions ------------------------------------------------------------------

def test_release_and_its_audit_event_are_atomic(monkeypatch, make_app):
    """If writing the audit event fails, the shipment must stay ON_HOLD (no release without a record)."""
    import pytest
    from fastapi import HTTPException  # noqa: F401
    from qcogate.human import release_shipment
    app = make_app({})
    app.db.execute("UPDATE shipments SET status='ON_HOLD' WHERE id='SHP-1142'")

    def boom(*a, **k):
        raise RuntimeError("audit store unavailable")
    monkeypatch.setattr(app.audit, "append_in", boom)
    with pytest.raises(RuntimeError):
        release_shipment(app, "SHP-1142", "checked by hand", override=True)
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"


def test_second_release_cannot_succeed(make_app):
    import pytest
    from fastapi import HTTPException
    from qcogate.human import release_shipment
    app = make_app({})
    app.db.execute("UPDATE shipments SET status='ON_HOLD' WHERE id='SHP-1142'")
    release_shipment(app, "SHP-1142", "checked by hand", override=True)
    with pytest.raises(HTTPException) as ei:
        release_shipment(app, "SHP-1142", "again", override=True)
    assert ei.value.status_code == 409
    assert len(app.db.query("SELECT 1 FROM audit_events WHERE event_type='HUMAN_RELEASED_SHIPMENT'")) == 1


def test_release_refused_while_a_newer_check_is_running(make_app):
    import pytest
    from fastapi import HTTPException
    from qcogate.db import utcnow
    from qcogate.human import release_shipment
    app = make_app({})
    app.db.execute("UPDATE shipments SET status='ON_HOLD' WHERE id='SHP-1142'")
    app.db.execute("INSERT INTO investigations(id, shipment_id, trigger, source_ref, state, started_at) "
                   "VALUES ('INV-running', 'SHP-1142', 'EMAIL', 'x', 'WAITING_FOR_LLM', ?)", (utcnow(),))
    with pytest.raises(HTTPException) as ei:
        release_shipment(app, "SHP-1142", "checked by hand", override=True)
    assert ei.value.status_code == 409 and "still" in ei.value.detail
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"


def test_release_body_keeps_the_reason_out_of_the_url_and_tokens_out_of_the_audit(make_app, settings, monkeypatch):
    from fastapi.testclient import TestClient
    from qcogate import api as api_mod
    app = make_app({})
    app.db.execute("UPDATE shipments SET status='ON_HOLD' WHERE id='SHP-1142'")
    monkeypatch.setitem(api_mod.STATE, "app", app)
    client = TestClient(api_mod.api)          # no context manager: the app lifespan (pollers) is not started
    r = client.post("/api/human/shipments/SHP-1142/release", json={"note": "checked by hand", "override": True},
                    headers={"X-Admin-Token": "test-admin"})
    assert r.status_code == 200, r.text
    ev = app.db.one("SELECT data FROM audit_events WHERE event_type='HUMAN_RELEASED_SHIPMENT'")
    assert "test-admin" not in ev["data"] and "checked by hand" in ev["data"]
    r2 = client.post("/api/human/shipments/SHP-1142/release", json={"note": "x"},
                     headers={"X-Admin-Token": "tést".encode("latin-1")})                      # non-ASCII: 401, not a crash
    assert r2.status_code == 401
