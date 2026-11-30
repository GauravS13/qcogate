"""FastAPI server: read API, live event stream (SSE), kill switch, human-only endpoints.

Run: uvicorn qcogate.api:api --port 8000   (from backend/)
"""
from __future__ import annotations

import asyncio
import hmac
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .app import App, build_app, make_inbox, poll_loop
from .config import REPO_ROOT
from .db import utcnow

STATE: dict[str, App] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    app = build_app()
    app.bus.bind_loop(asyncio.get_running_loop())
    STATE["app"] = app
    await app.investigator.resume_unfinished()
    inbox = make_inbox(app.settings)
    poller = asyncio.create_task(poll_loop(app, inbox)) if inbox else None
    watcher = asyncio.create_task(app.watcher.loop(app.settings.watch_interval_s))
    followup = asyncio.create_task(app.followup.loop()) if app.settings.followup_enabled else None
    datewatch = asyncio.create_task(app.datewatch.loop()) if app.settings.datewatch_enabled else None
    yield
    if datewatch:
        datewatch.cancel()
    if followup:
        followup.cancel()
    watcher.cancel()
    if poller:
        poller.cancel()
    await app.llm.aclose()
    app.db.close()


api = FastAPI(title="QCOGate", lifespan=lifespan)


@api.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                                               "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; "
                                               "object-src 'none'; base-uri 'none'")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


def _app() -> App:
    return STATE["app"]


def _require_admin(token: str | None, request: Request) -> None:
    expected = _app().settings.admin_token
    if not expected:
        raise HTTPException(403, "human-only endpoints are disabled: set ADMIN_TOKEN")
    # compare bytes: str compare_digest raises on non-ASCII header values (latin-1 decoded by Starlette)
    if not token or not hmac.compare_digest(token.encode("utf-8", "surrogateescape"),
                                            expected.encode("utf-8", "surrogateescape")):
        raise HTTPException(401, "admin token required")
    origin = request.headers.get("origin")
    if origin:
        o, b = urlsplit(origin), urlsplit(str(request.base_url))
        same = (o.scheme, o.hostname, o.port) == (b.scheme, b.hostname, b.port)
        local = o.scheme == "http" and o.hostname in ("localhost", "127.0.0.1")
        if not (same or local):
            raise HTTPException(403, "cross-origin request refused")


# ---- read API ------------------------------------------------------------------------------------
@api.get("/api/health")
def health():
    a = _app()
    llm = a.llm.status() if hasattr(a.llm, "status") else {"backend": a.settings.llm_backend, "models": []}
    llm["waiting_investigations"] = (a.db.one("SELECT COUNT(*) AS n FROM investigations WHERE state='WAITING_FOR_LLM'")
                                     or {"n": 0})["n"]
    return {"ok": True, "kill_switch_engaged": a.killswitch.engaged, "active_runs": a.killswitch.active(),
            "inbox_mode": a.settings.inbox_mode, "poll_interval_s": a.settings.poll_interval_s,
            "llm_backend": a.settings.llm_backend, "llm_model": a.settings.llm_model or None, "llm": llm,
            "followup": {"enabled": a.settings.followup_enabled, "after_s": a.settings.followup_after_s,
                         "escalate_after_s": a.settings.escalate_after_s}}


@api.get("/api/investigations")
def investigations():
    return _app().db.query("SELECT id, shipment_id, trigger, state, outcome, evaluated_as_of, started_at, finished_at, "
                           "error, llm_calls, cost_usd, llm_wait_attempts, next_retry_at FROM investigations "
                           "ORDER BY started_at DESC")


@api.get("/api/investigations/{inv_id}")
def investigation(inv_id: str):
    db = _app().db
    inv = db.one("SELECT * FROM investigations WHERE id=?", (inv_id,))
    if not inv:
        raise HTTPException(404)
    inv["result"] = json.loads(inv.pop("result_json") or "null")
    inv["documents"] = db.query("SELECT id, filename, sha256, size_bytes, page_count, doc_type, status FROM documents "
                                "WHERE investigation_id=?", (inv_id,))
    inv["actions"] = db.query("SELECT * FROM actions WHERE investigation_id=? ORDER BY created_at", (inv_id,))
    inv["events"] = db.query("SELECT seq, ts, actor, event_type, data, hash FROM audit_events WHERE investigation_id=? "
                             "ORDER BY seq", (inv_id,))
    return inv


@api.get("/api/documents/{doc_id}/pages/{page_no}")
def page_text(doc_id: str, page_no: int):
    row = _app().db.one("SELECT text FROM pages WHERE document_id=? AND page_no=?", (doc_id, page_no))
    if not row:
        raise HTTPException(404)
    return {"document_id": doc_id, "page_no": page_no, "text": row["text"]}  # the UI renders this as plain text only


@api.get("/api/shipments")
def shipments():
    return _app().db.query("SELECT * FROM shipments ORDER BY id")


@api.get("/api/shipments/{shipment_id}/journey")
def shipment_journey(shipment_id: str):
    from qcogate.journey import build_journey
    j = build_journey(_app().db, shipment_id)
    if j is None:
        raise HTTPException(404, "unknown shipment")
    return j


@api.get("/api/broker-tasks")
def broker_tasks():
    return _app().db.query("SELECT * FROM broker_tasks ORDER BY created_at DESC")


@api.get("/api/regulations")
def regulations():
    out = []
    for f in sorted((_app().settings.regulatory_dir / "qcos").glob("*.json")):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue  # an unreadable record never breaks the endpoint
        if not isinstance(rec, dict):
            continue
        rec.pop("exemptions", None)
        rec.setdefault("supersedes", [])
        rec.setdefault("sources", [])
        rec.setdefault("products", [])
        out.append(rec)
    return out


def _trap_run_time(f: Path, label: str, results) -> str:
    """When a trap run really ran (file times change on every clone): the "Run at <iso>" line of RESULTS-<label>.md,
    else the first event of the run's first trace, else the results file's modification time."""
    from datetime import datetime, timezone

    def iso(s: str) -> str | None:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat(timespec="seconds")

    try:
        m = re.search(r"^Run at (\S+)", (f.parent / f"RESULTS-{label}.md").read_text(encoding="utf-8"), re.M)
        if m and iso(m.group(1)):
            return iso(m.group(1))
    except OSError:
        pass
    for r in results if isinstance(results, list) else []:
        trace = r.get("trace") if isinstance(r, dict) else None
        if not trace:
            continue
        try:
            with (f.parent / trace).open(encoding="utf-8") as fh:
                ts = json.loads(fh.readline() or "{}").get("ts")
            if isinstance(ts, str) and iso(ts):
                return iso(ts)
        except (OSError, ValueError, AttributeError):
            pass
        break                                    # only the run's first trace
    return datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")


@api.get("/api/trap-runs")
def trap_runs():
    runs = []
    for f in sorted((REPO_ROOT / "tests" / "trap-pack").glob("results-*.json")):
        label = f.stem.removeprefix("results-")
        results = json.loads(f.read_text(encoding="utf-8"))
        runs.append({"label": label, "ran_at": _trap_run_time(f, label, results), "results": results})
    return runs


@api.get("/api/audit/verify")
def audit_verify(expected_head: str | None = None):
    r = _app().audit.verify(expected_head)
    return {"ok": r.ok, "checked": r.checked, "head": r.head, "error": r.error, "broken_at_seq": r.broken_at_seq}


@api.get("/api/reports/{inv_id}")
def report(inv_id: str):
    p = _app().settings.data_dir / "reports" / f"{Path(inv_id).name}.html"
    if not p.is_file():
        raise HTTPException(404)
    return FileResponse(p, media_type="text/html")


@api.get("/api/events")
async def events(request: Request, investigation_id: str | None = None):
    bus = _app().bus
    q = bus.subscribe()

    async def gen():
        try:
            yield "retry: 2000\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if investigation_id and ev.get("investigation_id") != investigation_id:
                    continue
                yield f"data: {json.dumps(ev, default=str)}\n\n"
        finally:
            bus.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


# ---- kill switch (deliberately easy to reach) ------------------------------------------------------
def _same_or_local_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return True  # CLI/curl/same-origin navigation
    o, b = urlsplit(origin), urlsplit(str(request.base_url))
    return (o.scheme, o.hostname, o.port) == (b.scheme, b.hostname, b.port) or \
        (o.scheme == "http" and o.hostname in ("localhost", "127.0.0.1"))


@api.post("/api/kill")
async def kill(request: Request, reason: str = "STOP pressed"):  # async: runs on the loop, so task.cancel() is safe
    if not _same_or_local_origin(request):  # token-free by design (easy to stop), but not from foreign web pages
        raise HTTPException(403, "cross-origin request refused")
    a = _app()
    killed = a.killswitch.kill_all(reason)
    a.audit.append("KILL_SWITCH_ENGAGED", {"reason": reason, "cancelled_runs": killed, "at": utcnow(),
                                           "note": "new runs and actions blocked until a human resets"},
                   actor="HUMAN_OPERATOR")
    return {"engaged": True, "cancelled_runs": killed}


@api.post("/api/investigations/{inv_id}/cancel")
async def cancel(inv_id: str, request: Request):
    if not _same_or_local_origin(request):  # token-free like /api/kill, but not from foreign web pages
        raise HTTPException(403, "cross-origin request refused")
    a = _app()
    ok = a.killswitch.cancel(inv_id, "cancelled by operator")
    a.audit.append("CANCEL_REQUESTED", {"found_running": ok}, actor="HUMAN_OPERATOR", investigation_id=inv_id)
    return {"cancelled": ok}


# ---- human-only (admin token; the agent process never calls these) ---------------------------------
@api.post("/api/human/kill/reset")
async def kill_reset(request: Request, x_admin_token: str | None = Header(default=None)):
    _require_admin(x_admin_token, request)
    a = _app()
    a.killswitch.reset()
    a.audit.append("KILL_SWITCH_RESET", {}, actor="HUMAN_ADMIN")
    return {"engaged": False}


class ReleaseBody(BaseModel):
    note: str = ""
    override: bool = False


@api.post("/api/human/shipments/{shipment_id}/release")
def release(shipment_id: str, request: Request, body: ReleaseBody | None = None, note: str = "",
            override: bool = False, x_admin_token: str | None = Header(default=None)):
    """The reason travels in a JSON body (kept out of URLs and access logs). The query form is still accepted."""
    _require_admin(x_admin_token, request)
    from .human import release_shipment
    if body is not None:
        note, override = body.note, body.override
    return release_shipment(_app(), shipment_id, note, override=override)


# ---- frontend (built Vite app), mounted last ---------------------------------------------------------
_dist = REPO_ROOT / "frontend" / "dist"
if _dist.is_dir():
    api.mount("/", StaticFiles(directory=_dist, html=True), name="ui")
