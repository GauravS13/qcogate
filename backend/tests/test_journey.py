"""The shipment journey: the whole autonomy loop in one time-ordered list."""
from __future__ import annotations

import dataclasses

from qcogate.journey import build_journey
from tests.test_followup import _later, _send


async def _walk_away(app):
    inv1 = await _send(app, "wrong_factory")
    assert [x["kind"] for x in await app.followup.scan_once(now=_later(49))] == ["send_supplier_reminder"]
    assert [x["kind"] for x in await app.followup.scan_once(now=_later(49 + 49))] == ["create_broker_task"]
    inv2 = await _send(app, "corrected")
    return inv1, inv2


async def test_walk_away_journey_is_ordered_and_attributed(make_app):
    app = make_app({})
    inv1, inv2 = await _walk_away(app)
    j = build_journey(app.db, "SHP-1142")
    assert j["shipment"]["id"] == "SHP-1142" and j["shipment"]["status"] == "ON_HOLD"
    steps = j["steps"]
    kinds = [s["kind"] for s in steps]

    # the loop, in order (a subsequence of the journey)
    loop = ["EMAIL_RECEIVED", "set_shipment_hold", "request_supplier_documents", "FOLLOWUP_DUE", "send_supplier_reminder",
            "ESCALATION", "FOLLOWUP_STOPPED", "EMAIL_RECEIVED", "SUPPLIER_REPLY", "RELEASE_CANDIDATE"]
    assert kinds[0] == "EMAIL_RECEIVED"
    it = iter(kinds)
    assert all(k in it for k in loop), kinds          # loop is a subsequence of the journey
    assert [s["at"] for s in steps] == sorted(s["at"] for s in steps)

    def one(kind):
        return next(s for s in steps if s["kind"] == kind)

    assert one("set_shipment_hold")["rule"] == "P-010" and one("set_shipment_hold")["title"] == "Shipment held"
    assert one("request_supplier_documents")["rule"] == "P-020"
    assert one("send_supplier_reminder")["rule"] == "P-025" and one("send_supplier_reminder")["title"] == "One reminder sent"
    assert one("ESCALATION")["rule"] == "P-026" and one("ESCALATION")["title"].startswith("ESCALATION")
    assert one("FOLLOWUP_STOPPED")["actor"] == "AGENT"
    assert one("EMAIL_RECEIVED")["actor"] == "SUPPLIER" and one("SUPPLIER_REPLY")["actor"] == "SUPPLIER"
    assert one("RELEASE_CANDIDATE")["actor"] == "AGENT"
    assert one("RELEASE_CANDIDATE")["investigation_id"] == inv2 and steps[0]["investigation_id"] == inv1
    assert [s["outcome"] for s in steps if s["kind"] == "ASSESSED"] == ["NON_COMPLIANT", "COMPLIANT"]
    # no duplicates: one step per action
    assert kinds.count("set_shipment_hold") == 1 and kinds.count("send_supplier_reminder") == 1
    assert not any("POLICY" in k for k in kinds)


async def test_human_release_is_the_last_step(make_app):
    app = make_app({})
    await _walk_away(app)
    app.audit.append("HUMAN_RELEASED_SHIPMENT", {"shipment_id": "SHP-1142"}, actor="HUMAN_ADMIN")
    steps = build_journey(app.db, "SHP-1142")["steps"]
    assert steps[-1]["kind"] == "HUMAN_RELEASED" and steps[-1]["actor"] == "HUMAN"
    assert [s["actor"] for s in steps].count("HUMAN") == 1


async def test_other_shipments_events_are_not_included(make_app):
    app = make_app({})
    await _walk_away(app)
    app.audit.append("HUMAN_RELEASED_SHIPMENT", {"shipment_id": "SHP-9999"}, actor="HUMAN_ADMIN")
    assert "HUMAN_RELEASED" not in [s["kind"] for s in build_journey(app.db, "SHP-1142")["steps"]]


def test_journey_endpoint_and_404(settings, monkeypatch):
    from fastapi.testclient import TestClient
    from qcogate import api as api_mod
    from qcogate.app import build_app

    s = dataclasses.replace(settings, inbox_mode="off")
    monkeypatch.setattr(api_mod, "build_app", lambda: build_app(s))
    with TestClient(api_mod.api) as client:
        assert client.get("/api/shipments/NOPE-1/journey").status_code == 404
        r = client.get("/api/shipments/SHP-1142/journey")
        assert r.status_code == 200 and r.json()["shipment"]["id"] == "SHP-1142" and r.json()["steps"] == []
