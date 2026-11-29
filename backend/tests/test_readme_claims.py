"""Machine-checks the README's walk-away claims against the audit trail, and the replay-mode contract."""
from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import BaseModel

from qcogate.inbox import parse_eml
from qcogate.llm import LLMClient, LLMError, Usage, _request_hash
from qcogate.samples import build_email


async def _send(app, name):
    raw, truth = build_email(name)
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    return inv


def _later(hours):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


def _events(app, inv=None):
    q, a = "SELECT event_type, data FROM audit_events", ()
    if inv:
        q, a = q + " WHERE investigation_id=?", (inv,)
    return [(e["event_type"], json.loads(e["data"])) for e in app.db.query(q + " ORDER BY seq", a)]


def _rules(app, inv):
    return [a["policy_rule"] for a in app.db.query("SELECT policy_rule FROM actions WHERE investigation_id=?", (inv,))]


async def test_walkaway_scenario_matches_readme(make_app, settings):
    app = make_app({})
    inv1 = await _send(app, "wrong_factory")
    assert app.db.one("SELECT outcome FROM investigations WHERE id=?", (inv1,))["outcome"] == "NON_COMPLIANT"
    decision = next(d for t, d in _events(app, inv1) if t == "DECISION")
    assert "CERT_FACILITY_MATCH_FAILED" in decision["finding_codes"]
    assert {"P-010", "P-030", "P-020"} <= set(_rules(app, inv1))
    kinds = {a["kind"] for a in app.db.query("SELECT kind FROM actions WHERE investigation_id=?", (inv1,))}
    assert {"set_shipment_hold", "create_broker_task", "request_supplier_documents"} <= kinds

    f = app.followup
    r1 = await f.scan_once(now=_later(49))
    assert [x["kind"] for x in r1] == ["send_supplier_reminder"] and r1[0]["policy_rule"] == "P-025"
    r2 = await f.scan_once(now=_later(100))
    assert [x["kind"] for x in r2] == ["create_broker_task"] and r2[0]["policy_rule"] == "P-026"
    assert app.db.one("SELECT title FROM broker_tasks WHERE title LIKE 'ESCALATION%'")
    assert "FOLLOWUP_STOPPED" in [t for t, _ in _events(app)]

    inv2 = await _send(app, "corrected")
    assert app.db.one("SELECT outcome FROM investigations WHERE id=?", (inv2,))["outcome"] == "COMPLIANT"
    assert app.db.one("SELECT title FROM broker_tasks WHERE investigation_id=?", (inv2,))["title"].startswith("Release candidate")
    assert app.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "ON_HOLD"

    assert len(app.db.query("SELECT 1 FROM actions WHERE kind='send_supplier_reminder'")) == 1
    mails = list(settings.outbox_folder.glob("*.eml"))
    assert len(mails) == 2
    tos = set()
    for m in mails:
        line = next(l for l in m.read_text(encoding="utf-8", errors="replace").splitlines() if l.lower().startswith("to:"))
        tos.add(line.lower())
    assert len(tos) == 1 and "brightpan" in next(iter(tos))   # both to the master-data contact
    assert app.audit.verify().ok


class _S(BaseModel):
    x: int


def _replay_client(settings, tmp_path, rec):
    d = tmp_path / "rec"
    d.mkdir()
    (d / "recordings.jsonl").write_text(json.dumps(rec) + "\n", encoding="utf-8")
    return LLMClient(dataclasses.replace(settings, llm_backend="replay", llm_record_dir=d))


async def test_replay_hit_and_miss(settings, tmp_path):
    rec = {"request_hash": _request_hash("sys", "doc A", "_S"), "parsed": {"x": 7}, "model": "gemini-test"}
    c = _replay_client(settings, tmp_path, rec)
    kw = dict(schema=_S, usage=Usage(), max_calls=5, max_cost=1.0)
    hit = await c.complete_json(system="sys", user="doc A", **kw)
    assert hit.replayed is True and hit.data.x == 7 and hit.model == "gemini-test"
    with pytest.raises(LLMError, match="no recorded response for this document.*Failing closed: no assessment, no actions"):
        await c.complete_json(system="sys", user="doc B", **kw)
