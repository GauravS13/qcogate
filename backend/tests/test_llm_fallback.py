"""LLM resilience: model chain, per-model cooldown, wait-and-retry, give-up with a human task. No network."""
from __future__ import annotations

import asyncio
import dataclasses
import json

import httpx
import pytest
from pydantic import BaseModel

from qcogate.inbox import parse_eml
from qcogate.llm import LLMClient, LLMError, LLMResult, LLMUnavailable, Usage
from qcogate.models import DocumentExtraction
from qcogate.samples import build_email


class Ping(BaseModel):
    status: str


def _client(settings, handler, models=("m-primary", "m-second", "m-third"), cooldown=60):
    s = dataclasses.replace(settings, llm_backend="openai_compat", llm_api_key="test-key", llm_model=models[0],
                            llm_fallback_models=tuple(models[1:]), llm_cooldown_s=cooldown,
                            llm_base_url="https://llm.test/v1")
    c = LLMClient(s)
    c._http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://llm.test/v1")
    return c


def _ok(content='{"status": "ok"}'):
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}],
                                     "usage": {"prompt_tokens": 10, "completion_tokens": 5}})


async def _call(c, events):
    return await c.complete_json(system="s", user="u", schema=Ping, usage=Usage(), max_calls=20, max_cost=1.0,
                                 on_event=lambda t, d: events.append((t, d)))


async def test_overloaded_primary_falls_back_and_is_paused_after_repeat_failures(settings, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _nosleep)
    seen = []

    def handler(req):
        model = json.loads(req.content)["model"]
        seen.append(model)
        return httpx.Response(503) if model == "m-primary" else _ok()

    c, events = _client(settings, handler), []
    r = await _call(c, events)
    assert r.model == "m-second" and c.active_model == "m-second"
    kinds = [t for t, _ in events]
    assert kinds == ["LLM_RETRY", "LLM_FALLBACK"]
    assert events[1][1]["from"] == "m-primary" and events[1][1]["to"] == "m-second"
    # second call: primary fails again -> paused (circuit open), so the third call skips it entirely
    await _call(c, events)
    assert "LLM_MODEL_COOLDOWN" in [t for t, _ in events]
    st = {m["name"]: m for m in c.status()["models"]}
    assert st["m-primary"]["state"] == "cooling_down" and st["m-primary"]["cooldown_until"]
    assert st["m-second"]["state"] == "ok"
    before = seen.count("m-primary")
    await _call(c, events)
    assert seen.count("m-primary") == before          # paused model is not called


async def test_retry_after_header_pauses_immediately(settings, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _nosleep)

    def handler(req):
        model = json.loads(req.content)["model"]
        return httpx.Response(429, headers={"retry-after": "120"}) if model == "m-primary" else _ok()

    c, events = _client(settings, handler), []
    await _call(c, events)
    cd = [d for t, d in events if t == "LLM_MODEL_COOLDOWN"]
    assert cd and cd[0]["model"] == "m-primary"
    assert "LLM_RETRY" not in [t for t, _ in events]   # a long Retry-After is not retried in place


async def test_every_model_down_raises_unavailable_with_retry_hint(settings, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _nosleep)
    c, events = _client(settings, lambda req: httpx.Response(503), cooldown=30), []
    with pytest.raises(LLMUnavailable) as ei:
        await _call(c, events)
    with pytest.raises(LLMUnavailable) as ei:          # second round pauses every model
        await _call(c, events)
    assert 5 <= ei.value.retry_after_s <= 30
    assert events[-1][0] == "LLM_UNAVAILABLE"


async def test_rejected_key_fails_closed_without_fallback(settings, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _nosleep)
    seen = []

    def handler(req):
        seen.append(json.loads(req.content)["model"])
        return httpx.Response(401)

    with pytest.raises(LLMError) as ei:
        await _call(_client(settings, handler), [])
    assert not isinstance(ei.value, LLMUnavailable) and seen == ["m-primary"]


async def test_unknown_model_is_skipped_and_bad_output_everywhere_is_a_failure_not_an_outage(settings, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _nosleep)

    def handler(req):
        return httpx.Response(404, text="model not found") if json.loads(req.content)["model"] == "m-primary" else _ok()

    c, events = _client(settings, handler), []
    assert (await _call(c, events)).model == "m-second"
    assert any(t == "LLM_MODEL_COOLDOWN" and d["model"] == "m-primary" for t, d in events)
    bad = _client(settings, lambda req: _ok("not json at all"))
    with pytest.raises(LLMError) as ei:
        await _call(bad, [])
    assert not isinstance(ei.value, LLMUnavailable)


async def _nosleep(*_a, **_k):
    return None


# ---- agent level: wait, resume, give up ------------------------------------------------------------------

class FlakyLLM:
    """Raises LLMUnavailable for the first `fail_calls` calls, then answers from ground truth."""

    def __init__(self, truth, fail_calls):
        self.truth, self.fail_calls, self.calls, self.served = truth, fail_calls, 0, []

    def status(self):
        return {"backend": "fake", "models": [], "chain": [], "active_model": None}

    async def complete_json(self, *, system, user, schema, usage, max_calls, max_cost, on_event=None):
        import re
        self.calls += 1
        fn = re.search(r'<document filename="([^"]+)">', user).group(1)
        if self.calls <= self.fail_calls:
            if on_event:
                on_event("LLM_UNAVAILABLE", {"models": ["fake"], "retry_after_s": 0})
            raise LLMUnavailable("fake outage", 0.1)
        self.served.append(fn)
        usage.calls += 1
        return LLMResult(DocumentExtraction.model_validate(self.truth.get(fn) or {"doc_type": "OTHER"}), False,
                         f"fake-{fn}", usage, model="fake-model")

    async def aclose(self):
        pass


def _app(settings, llm, schedule):
    from datetime import date
    from qcogate.app import build_app
    s = dataclasses.replace(settings, llm_wait_schedule_s=schedule)
    app = build_app(s, llm=llm)
    app.investigator.as_of_override = date(2026, 11, 28)
    return app


async def test_waits_for_the_llm_then_completes_and_reuses_finished_extractions(settings):
    raw, truth = build_email("wrong_factory")
    # documents are extracted one by one: let the first two succeed, then simulate an outage
    llm = FlakyLLM(truth, fail_calls=0)
    orig = llm.complete_json
    state = {"n": 0}

    async def flaky(**kw):
        state["n"] += 1
        if state["n"] == 3:
            raise LLMUnavailable("fake outage", 0.1)
        return await orig(**kw)

    llm.complete_json = flaky
    app = _app(settings, llm, (3, 3))
    inv = await app.investigator.start_from_email(parse_eml(raw))
    for _ in range(40):
        await asyncio.sleep(0.05)
        if app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "WAITING_FOR_LLM":
            break
    row = app.db.one("SELECT state, llm_wait_attempts, next_retry_at FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "WAITING_FOR_LLM" and row["llm_wait_attempts"] == 1 and row["next_retry_at"]
    assert not app.db.query("SELECT 1 FROM actions WHERE investigation_id=?", (inv,))   # nothing acted on while waiting
    await app.investigator.wait(inv)
    row = app.db.one("SELECT state, outcome FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "COMPLETED" and row["outcome"] == "NON_COMPLIANT"
    types = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events WHERE investigation_id=?", (inv,))]
    assert "WAITING_FOR_LLM" in types and "LLM_RETRY_RESUMED" in types
    reused = app.db.query("SELECT data FROM audit_events WHERE investigation_id=? AND event_type='EXTRACTION_REUSED'", (inv,))
    assert len(reused) == 2                                   # the two finished documents were not re-sent
    assert len(llm.served) == len(set(llm.served))            # no document extracted twice
    assert app.audit.verify().ok
    app.db.close()


async def test_gives_up_after_the_schedule_and_hands_it_to_a_person(settings):
    raw, truth = build_email("wrong_factory")
    app = _app(settings, FlakyLLM(truth, fail_calls=10_000), (1,))
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    row = app.db.one("SELECT state, outcome, error FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "FAILED" and row["outcome"] is None and "LLM unavailable" in row["error"]
    acts = app.db.query("SELECT kind, status FROM actions WHERE investigation_id=?", (inv,))
    assert acts == [{"kind": "create_broker_task", "status": "COMPLETED"}]             # no hold, no email
    task = app.db.one("SELECT title FROM broker_tasks WHERE investigation_id=?", (inv,))
    assert "language model unavailable" in task["title"]
    types = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events WHERE investigation_id=?", (inv,))]
    assert "LLM_GAVE_UP" in types and "RUN_FAILED" in types
    app.db.close()


async def test_kill_switch_stops_a_run_that_is_waiting_for_the_llm(settings):
    raw, truth = build_email("wrong_factory")
    app = _app(settings, FlakyLLM(truth, fail_calls=10_000), (60,))
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await asyncio.sleep(0.5)
    assert app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "WAITING_FOR_LLM"
    app.killswitch.kill_all("test STOP while waiting")
    await asyncio.wait_for(app.investigator.wait(inv), timeout=5)
    assert app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "CANCELLED"
    assert not app.db.query("SELECT 1 FROM actions WHERE investigation_id=?", (inv,))
    app.db.close()


async def test_review5_misconfigured_chain_fails_fast_and_a_bad_request_does_not_pause(settings, monkeypatch):
    monkeypatch.setattr(asyncio, "sleep", _nosleep)
    with pytest.raises(LLMError) as ei:                       # every model 404: config error, no 45-minute wait
        await _call(_client(settings, lambda req: httpx.Response(404, text="secret body")), [])
    assert not isinstance(ei.value, LLMUnavailable) and "secret body" not in str(ei.value)

    def handler(req):
        return httpx.Response(400, text="doc too long") if json.loads(req.content)["model"] == "m-primary" else _ok()
    c, events = _client(settings, handler), []
    assert (await _call(c, events)).model == "m-second"
    assert not [d for t, d in events if t == "LLM_MODEL_COOLDOWN"]            # one bad request pauses nobody
    assert all("doc too long" not in json.dumps(m) for m in c.status()["models"])


async def test_review5_heading_override_review_flag_survives_reuse(make_app):
    raw, _truth = build_email("wrong_factory")
    app = make_app({})                                         # extractor says OTHER for everything
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    rows = app.db.query("SELECT filename, doc_type, extraction FROM documents WHERE investigation_id=? "
                        "AND extraction IS NOT NULL", (inv,))
    overridden = [r for r in rows if r["doc_type"] not in ("OTHER", "EMAIL_BODY")]
    assert overridden, "heading fallback should classify at least one PDF"
    assert all(json.loads(r["extraction"])["doc_type"] == "OTHER" for r in overridden)   # raw extractor output stored
    codes1 = sorted(f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv,))
                    if f["code"].startswith("DOC_TYPE"))
    sid = app.db.one("SELECT shipment_id FROM investigations WHERE id=?", (inv,))["shipment_id"]
    inv2 = await app.investigator.start_reevaluation(sid, inv, "test reuse")
    await app.investigator.wait(inv2)
    codes2 = sorted(f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv2,))
                    if f["code"].startswith("DOC_TYPE"))
    assert codes1 == codes2                                    # review findings re-created on reuse
