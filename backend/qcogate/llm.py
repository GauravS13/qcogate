"""Provider-agnostic LLM client using the OpenAI-compatible /chat/completions API (Gemini, Groq,
Ollama and OpenRouter all expose it). Uses JSON mode plus Pydantic validation, bounded retries,
per-run call and cost budgets, and cancellable httpx requests. Every live call is recorded so
that `replay` mode can rerun an investigation for $0, clearly labelled as REPLAYED.

Resilience (free tiers get overloaded):
  * a model chain: LLM_MODEL first, then LLM_MODEL_FALLBACKS, on the same endpoint and key;
  * a per-model circuit breaker: after repeated transient failures (429, 5xx, timeouts) a model is
    paused for LLM_COOLDOWN_SECONDS (or the provider's Retry-After, whichever is longer);
  * when every model is paused, LLMUnavailable tells the caller when to try again. The agent then
    waits and retries; it never guesses.
Every retry, pause and switch is reported through `on_event`, so it lands in the audit trail and the
live monitor. A fallback model goes through exactly the same grounding as the primary, so a weaker
model can only lose facts (pushing the outcome to NEEDS_REVIEW); it cannot invent a COMPLIANT result."""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from .config import Settings

T = TypeVar("T", bound=BaseModel)
EventFn = Callable[[str, dict], None]


class LLMError(RuntimeError):
    pass


class BudgetExceeded(LLMError):
    pass


class LLMUnavailable(LLMError):
    """Every model in the chain is paused or failing. Try again after `retry_after_s`."""

    def __init__(self, message: str, retry_after_s: float):
        super().__init__(message)
        self.retry_after_s = retry_after_s


class _Transient(Exception):
    def __init__(self, reason: str, retry_after: float | None = None):
        super().__init__(reason)
        self.reason, self.retry_after = reason, retry_after


class _ModelUnusable(Exception):
    """This model cannot serve the request; try the next one. `pause` for configuration errors (unknown model),
    not for a single invalid output."""

    def __init__(self, reason: str, pause: bool = True):
        super().__init__(reason)
        self.pause = pause


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


@dataclass
class LLMResult:
    data: BaseModel
    replayed: bool
    request_hash: str
    usage: Usage = field(default_factory=Usage)
    model: str = ""


@dataclass
class ModelHealth:
    name: str
    failures: int = 0                 # consecutive transient failures
    open_until: float = 0.0           # monotonic time until which the model is paused
    cooldown_until: str | None = None  # same, as ISO-8601 UTC for the UI
    last_error: str | None = None     # status code and a fixed label only, never provider body text
    last_ok_at: str | None = None
    used: bool = False
    pause_kind: str = ""              # "transient" (outage: worth waiting for) or "config" (will not fix itself)

    def paused(self, now: float) -> bool:
        return self.open_until > now

    def as_dict(self, now: float) -> dict:
        state = "cooling_down" if self.paused(now) else ("ok" if self.last_ok_at else "unknown")
        return {"name": self.name, "state": state, "failures": self.failures,
                "cooldown_until": self.cooldown_until if self.paused(now) else None,
                "last_error": self.last_error, "last_ok_at": self.last_ok_at}


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _request_hash(system: str, user: str, schema_name: str) -> str:
    # The model is left out on purpose, so a replay works whichever model recorded it.
    return hashlib.sha256(f"{schema_name}\x00{system}\x00{user}".encode()).hexdigest()[:24]


def _parse_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in model output")
    return json.loads(t[start:end + 1])


def _retry_after(r: httpx.Response) -> float | None:
    v = r.headers.get("retry-after")
    try:
        return max(0.0, float(v)) if v is not None else None
    except ValueError:
        return None


class LLMClient:
    PAUSE_AFTER_FAILURES = 2
    MAX_COOLDOWN_S = 900

    def __init__(self, settings: Settings):
        self.s = settings
        self.mode = settings.llm_backend
        self._http: httpx.AsyncClient | None = None
        self._recordings: dict[str, dict] = {}
        chain = settings.llm_models if hasattr(settings, "llm_models") else (settings.llm_model,)
        self.chain: tuple[str, ...] = tuple(m for m in chain if m)
        self.health: dict[str, ModelHealth] = {m: ModelHealth(m) for m in self.chain}
        self.active_model: str | None = None
        if self.mode == "replay":
            self._load_recordings()

    # ---- status for the API / UI ------------------------------------------
    def status(self) -> dict:
        now = time.monotonic()
        return {"backend": self.mode, "active_model": self.active_model, "chain": list(self.chain),
                "wait_schedule_s": list(getattr(self.s, "llm_wait_schedule_s", (60, 300, 900))),
                "models": [self.health[m].as_dict(now) for m in self.chain]}

    # ---- recording / replay ---------------------------------------------
    def _rec_file(self) -> Path:
        return self.s.llm_record_dir / "recordings.jsonl"

    def _load_recordings(self) -> None:
        f = self._rec_file()
        if f.is_file():
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._recordings[rec["request_hash"]] = rec

    def _record(self, rec: dict) -> None:
        self.s.llm_record_dir.mkdir(parents=True, exist_ok=True)
        with self._rec_file().open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # ---- circuit breaker --------------------------------------------------
    def _pause(self, h: ModelHealth, reason: str, seconds: float, emit: EventFn, kind: str = "transient") -> None:
        h.pause_kind = kind
        seconds = min(max(seconds, 1.0), self.MAX_COOLDOWN_S)
        h.open_until = time.monotonic() + seconds
        h.cooldown_until = _utc_iso(datetime.now(timezone.utc) + timedelta(seconds=seconds))
        emit("LLM_MODEL_COOLDOWN", {"model": h.name, "until": h.cooldown_until, "reason": reason[:200],
                                    "failures": h.failures})

    def _transient_failure(self, h: ModelHealth, exc: _Transient, emit: EventFn) -> None:
        h.failures += 1
        h.last_error = exc.reason[:200]
        cooldown = float(getattr(self.s, "llm_cooldown_s", 60))
        if h.failures >= self.PAUSE_AFTER_FAILURES or (exc.retry_after or 0) > 10:
            self._pause(h, exc.reason, max(cooldown, exc.retry_after or 0), emit)

    # ---- main entry -----------------------------------------------------
    async def complete_json(self, *, system: str, user: str, schema: type[T], usage: Usage,
                            max_calls: int, max_cost: float, on_event: EventFn | None = None) -> LLMResult:
        emit: EventFn = on_event or (lambda _t, _d: None)
        rh = _request_hash(system, user, schema.__name__)
        if self.mode == "replay":
            rec = self._recordings.get(rh)
            if rec is None:
                raise LLMError(("replay mode: no recorded response for this document (replay covers the demo shipments and the Trap Pack; "
                               "set LLM_BACKEND=openai_compat and LLM_API_KEY for new documents). "
                               "Failing closed: no assessment, no actions."))
            return LLMResult(schema.model_validate(rec["parsed"]), True, rh, usage, model=rec.get("model", ""))
        if not self.s.llm_api_key and "localhost" not in self.s.llm_base_url and "127.0.0.1" not in self.s.llm_base_url:
            raise LLMError("LLM_API_KEY is not set (see .env.example), or use LLM_BACKEND=replay or a local Ollama URL")
        if not self.chain:
            raise LLMError("LLM_MODEL is not set (see .env.example)")

        last_reason = ""
        prev: str | None = None
        outage = False                     # at least one model was paused or failed transiently
        for model in self.chain:
            h = self.health[model]
            if h.paused(time.monotonic()):
                last_reason = f"{model} paused until {h.cooldown_until} ({h.last_error or h.pause_kind})"
                outage = outage or h.pause_kind == "transient"
                continue
            if prev is not None:
                emit("LLM_FALLBACK", {"from": prev, "to": model, "reason": last_reason[:200]})
            try:
                result = await self._complete_with(model, system, user, schema, usage, max_calls, max_cost, rh, emit)
            except _Transient as exc:
                self._transient_failure(h, exc, emit)
                last_reason, prev, outage = f"{model}: {exc.reason}", model, True
                continue
            except _ModelUnusable as exc:
                h.last_error = str(exc)[:200]
                if exc.pause:   # model not found: a configuration problem, it will not fix itself by waiting
                    self._pause(h, str(exc), self.MAX_COOLDOWN_S, emit, kind="config")
                last_reason, prev = f"{model}: {exc}", model
                continue
            h.failures, h.last_error, h.used = 0, None, True
            h.last_ok_at = _utc_iso()
            self.active_model = model
            return result

        if not outage:
            # No model is overloaded: they are misconfigured (404), rejected this request (400/413/422) or returned
            # invalid output. Waiting will not help, so fail closed now with a clear reason.
            raise LLMError(f"no model could serve this request ({last_reason[:200]})")
        now = time.monotonic()
        waits = [self.health[m].open_until - now for m in self.chain if self.health[m].paused(now)]
        retry_after = max(5.0, min(waits)) if waits else float(getattr(self.s, "llm_cooldown_s", 60))
        emit("LLM_UNAVAILABLE", {"models": list(self.chain), "retry_after_s": round(retry_after),
                                 "reason": last_reason[:200]})
        raise LLMUnavailable(f"all LLM models unavailable ({last_reason[:200]})", retry_after)

    async def _complete_with(self, model: str, system: str, user: str, schema: type[T], usage: Usage,
                             max_calls: int, max_cost: float, rh: str, emit: EventFn) -> LLMResult:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        last_err: Exception | None = None
        for _repair in range(2):  # one repair attempt when the output is invalid JSON or fails validation
            if usage.calls >= max_calls:
                raise BudgetExceeded(f"LLM call budget reached ({max_calls})")
            if usage.cost_usd >= max_cost:
                raise BudgetExceeded(f"LLM cost budget reached (${max_cost:.2f})")
            text, tin, tout = await self._post(messages, model, emit)
            usage.calls += 1
            usage.input_tokens += tin
            usage.output_tokens += tout
            usage.cost_usd += tin / 1e6 * self.s.llm_price_in_per_mtok + tout / 1e6 * self.s.llm_price_out_per_mtok
            try:
                parsed = schema.model_validate(_parse_json(text))
                self._record({"request_hash": rh, "model": model, "schema": schema.__name__,
                              "parsed": parsed.model_dump(mode="json")})
                return LLMResult(parsed, False, rh, usage, model=model)
            except (ValueError, ValidationError) as exc:
                last_err = exc
                messages += [{"role": "assistant", "content": text[:4000]},
                             {"role": "user", "content": f"Your output was invalid: {str(exc)[:500]}. "
                                                         "Return ONLY one JSON object matching the schema."}]
        # Invalid output twice: a different model may do better, but this is not an outage.
        # The validation message can quote document text: keep only the error type.
        raise _ModelUnusable(f"invalid output after repair ({type(last_err).__name__})", pause=False)

    async def _post(self, messages: list[dict], model: str, emit: EventFn) -> tuple[str, int, int]:
        if self._http is None:
            headers = {"Content-Type": "application/json"}
            if self.s.llm_api_key:
                headers["Authorization"] = f"Bearer {self.s.llm_api_key}"
            self._http = httpx.AsyncClient(base_url=self.s.llm_base_url.rstrip("/"), headers=headers,
                                           timeout=self.s.llm_timeout_s)
        body: dict = {"model": model, "messages": messages, "response_format": {"type": "json_object"}}
        if self.s.llm_temperature is not None:
            body["temperature"] = self.s.llm_temperature
        for attempt in (1, 2):  # one quick retry on the same model, then the caller falls back
            reason, ra = "", None
            try:
                r = await self._http.post("/chat/completions", json=body)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                reason = f"{type(exc).__name__}"
            else:
                if r.status_code in (401, 403):
                    raise LLMError(f"LLM HTTP {r.status_code}: the API key was rejected")  # affects every model
                if r.status_code == 429 or r.status_code >= 500:
                    reason, ra = f"HTTP {r.status_code}{' (overloaded)' if r.status_code == 503 else ''}" \
                                 f"{' (rate limited)' if r.status_code == 429 else ''}", _retry_after(r)
                elif r.status_code in (404, 410):
                    raise _ModelUnusable(f"HTTP {r.status_code} (model not found)", pause=True)
                elif r.status_code >= 400:   # caused by this request (too long, filtered, bad key on some providers)
                    raise _ModelUnusable(f"HTTP {r.status_code} (request rejected)", pause=False)
                else:
                    payload = r.json()
                    text = payload["choices"][0]["message"].get("content") or ""
                    u = payload.get("usage") or {}
                    return text, int(u.get("prompt_tokens", 0)), int(u.get("completion_tokens", 0))
            if attempt == 2 or (ra is not None and ra > 10):
                raise _Transient(reason, ra)
            wait = min(ra if ra is not None else 1.5 + random.random() * 1.5, 10.0)   # jitter, never long
            emit("LLM_RETRY", {"model": model, "attempt": attempt, "reason": reason, "wait_s": round(wait, 1)})
            await asyncio.sleep(wait)
        raise _Transient("unreachable")

    async def aclose(self) -> None:
        if self._http is not None:
            await self._http.aclose()
            self._http = None
