"""QCOGate CLI.

  python -m qcogate.cli make-samples [wrong_factory injection cans]   write demo .eml files into INBOX_FOLDER
  python -m qcogate.cli run-once                                       poll the inbox once and wait for the investigations
  python -m qcogate.cli audit-verify [--expected-head HASH]            verify the hash-chained audit trail
  python -m qcogate.cli serve [--port 8000]                            start the API server and inbox watcher
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

from .app import build_app, make_inbox, poll_once
from .config import load_settings
from .samples import SCENARIOS, write_email


def _deliver_to_folder(folder: Path, raw: bytes, name: str) -> Path:
    """Drop one email into the folder inbox atomically. FolderInbox polls only `*.eml`, so the bytes are written under
    a `.tmp` name first and then renamed to a unique `*.eml`: the poller never reads a half-written file."""
    folder.mkdir(parents=True, exist_ok=True)
    final = folder / f"{name}-{uuid.uuid4().hex[:12]}.eml"
    tmp = folder / f".{final.stem}.tmp"
    tmp.write_bytes(raw)
    os.replace(tmp, final)
    return final


def _deliver_email(s, name: str, raw: bytes) -> Path | None:
    """Deliver a demo supplier email the way the running server reads mail: into INBOX_FOLDER in folder mode (no
    Docker), otherwise over SMTP to the sandbox. Returns the file written in folder mode."""
    if s.inbox_mode == "folder":
        return _deliver_to_folder(s.inbox_folder, raw, name)
    import smtplib
    with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
        smtp.sendmail(SCENARIOS[name]["from"], [s.imap_user], raw)
    return None


def _run_once() -> int:
    async def go():
        app = build_app()
        try:
            inbox = make_inbox(app.settings)
            started = await poll_once(app, inbox)
            if not started:
                print("No new emails in the inbox.")
            for inv in started:
                await app.investigator.wait(inv)
                row = app.db.one("SELECT id, state, outcome, error, llm_calls, cost_usd FROM investigations WHERE id=?", (inv,))
                acts = app.db.query("SELECT kind, status, policy_rule FROM actions WHERE investigation_id=?", (inv,))
                print(json.dumps({**row, "actions": acts}, indent=2))
            v = app.audit.verify()
            print(f"audit chain: {'OK' if v.ok else 'BROKEN'} ({v.checked} events), head {v.head[:16]}...")
        finally:
            await app.llm.aclose()
            app.db.close()
    asyncio.run(go())
    return 0


def _demo(pause_s: float) -> int:
    """One trigger, then hands off. Feeds inputs into the running server (emails over SMTP, or into the folder inbox
    without Docker, and a regulation file) and only *watches* the shared database; the server's agent does all the
    work unattended."""
    import time

    from .db import Database
    from .samples import build_email

    s = load_settings()
    db = Database(s.db_path)

    def say(msg: str) -> None:
        print(f"[demo {time.strftime('%H:%M:%S')}] {msg}", flush=True)

    def ids() -> set[str]:
        return {r["id"] for r in db.query("SELECT id FROM investigations")}

    def wait_new(before: set[str], timeout: float = 240) -> dict | None:
        t0 = time.time()
        while time.time() - t0 < timeout:
            for r in db.query("SELECT id, shipment_id, trigger, state, outcome FROM investigations"):
                if r["id"] not in before and r["state"] in ("COMPLETED", "FAILED", "CANCELLED"):
                    acts = db.query("SELECT kind, status FROM actions WHERE investigation_id=?", (r["id"],))
                    say(f"  -> {r['id']} ({r['trigger']}) {r['state']} {r['outcome'] or ''} "
                        f"actions: {', '.join(a['kind'] + ':' + a['status'] for a in acts) or 'none'}")
                    return r
            time.sleep(2)
        say("  -> timed out waiting (check the monitor)")
        return None

    def send(name: str) -> dict | None:
        before = ids()
        raw, _ = build_email(name, to_addr=s.imap_user)
        _deliver_email(s, name, raw)            # folder inbox without Docker, SMTP otherwise
        say(f"supplier email '{name}' delivered to the sandbox inbox; the agent picks it up on its own")
        return wait_new(before)

    say("Stage: registry as it was before 13 Oct 2026 (only S.O. 219(E))")
    main(["demo-watch-setup"])
    time.sleep(s.watch_interval_s + 3)       # let the running server re-sync its registry
    for name in ("wrong_factory", "injection", "cans"):
        send(name)
        time.sleep(pause_s)
    say("The Second Order (S.O. 5624(E), 13 Oct 2026) arrives in the source registry")
    before = ids()
    main(["regulation-drop"])
    wait_new(before)
    tasks = db.query("SELECT title FROM broker_tasks WHERE title LIKE 'Release candidate%'")
    say(f"release-candidate tasks: {len(tasks)} (the agent never releases; a human decides)")
    db.close()
    return 0


def _walkaway() -> int:
    """The walk-away demo: one trigger, then the running server works alone. It holds the shipment, asks the
    supplier, nudges once when they go quiet, then stops and hands over to a person. When corrected documents
    finally arrive it re-checks and flags a release candidate; it never releases. This command only feeds two
    supplier emails (the second plays the late reply) and watches the shared database."""
    import smtplib
    import time

    from .db import Database
    from .samples import build_email

    s = load_settings()
    t0 = time.time()

    def say(msg: str) -> None:
        print(f"[walk-away +{int(time.time() - t0):>3}s] {msg}", flush=True)

    folder = s.inbox_mode == "folder"           # no Docker: emails go into INBOX_FOLDER, read by `cli serve`
    if not s.followup_enabled or s.followup_after_s > 300 or s.escalate_after_s > 300:
        print("The server's follow-up timers are long (production defaults are 48 h). For the demo, set these in .env "
              "(edit the existing lines):\n"
              "  FOLLOWUP_ENABLED=1\n  FOLLOWUP_AFTER_S=20\n  ESCALATE_AFTER_S=20\n  FOLLOWUP_SCAN_SECONDS=5\n"
              + ("then restart the server: python -m qcogate.cli serve" if folder else
                 "then run: docker compose up -d --force-recreate app"))
        return 2
    db = Database(s.db_path)
    if db.one("SELECT 1 FROM actions WHERE shipment_id='SHP-1142'"):
        db.close()
        print("Shipment SHP-1142 already has history. Start from a clean sandbox: "
              + (f"stop the server, delete the data folder {s.data_dir}, then start it again: "
                 "python -m qcogate.cli serve" if folder else "docker compose down -v && docker compose up -d"))
        return 2

    def wait_for(sql: str, args: tuple, timeout: float) -> dict | None:
        end = time.time() + timeout
        while time.time() < end:
            row = db.one(sql, args)
            if row:
                return row
            time.sleep(1)
        return None

    def send(name: str) -> str | None:
        before = {r["id"] for r in db.query("SELECT id FROM investigations")}
        raw, _ = build_email(name, to_addr=s.imap_user)
        if folder:
            _deliver_to_folder(s.inbox_folder, raw, name)
        else:
            with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=10) as smtp:
                smtp.sendmail(SCENARIOS[name]["from"], [s.imap_user], raw)
        end = time.time() + 240
        while time.time() < end:
            for r in db.query("SELECT id, state, outcome FROM investigations"):
                if r["id"] not in before and r["state"] in ("COMPLETED", "FAILED", "CANCELLED"):
                    return r["id"]
            time.sleep(2)
        return None

    say("Trigger: the supplier emails the shipment documents for PO-2026-1142. Hands off from here.")
    inv = send("wrong_factory")
    if not inv:
        say("timed out waiting for the investigation (check the monitor)")
        return 1
    row = db.one("SELECT outcome FROM investigations WHERE id=?", (inv,))
    acts = db.query("SELECT kind, status, policy_rule FROM actions WHERE investigation_id=?", (inv,))
    say(f"{inv}: {row['outcome']} (valid licence, wrong factory). Actions: "
        + ", ".join(f"{a['kind']} [{a['policy_rule']}]" for a in acts))
    say(f"The supplier goes quiet. The agent waits {s.followup_after_s}s (48 h in production)...")
    rem = wait_for("SELECT status, policy_rule FROM actions WHERE kind='send_supplier_reminder' AND shipment_id=? "
                   "AND status NOT IN ('PENDING')", ("SHP-1142",), s.followup_after_s + 90)
    if not rem:
        say("no reminder seen (is FOLLOWUP_ENABLED=1 on the server?)")
        return 1
    verb = "sent to the master-data contact" if rem["status"] == "COMPLETED" else f"attempted, status {rem['status']}"
    say(f"One reminder {verb} [{rem['policy_rule']}]. Still silent...")
    esc = wait_for("SELECT title FROM broker_tasks WHERE shipment_id=? AND title LIKE 'ESCALATION%'", ("SHP-1142",),
                   s.escalate_after_s + 90)
    if not esc:
        say("no escalation seen")
        return 1
    say(f"The agent STOPS and hands over [P-026]: \"{esc['title']}\". It will send nothing more.")
    say("Much later the supplier replies with corrected documents (goods made at the licensed Ningbo factory).")
    inv2 = send("corrected")
    if inv2:
        row = db.one("SELECT outcome FROM investigations WHERE id=?", (inv2,))
        task = db.one("SELECT title FROM broker_tasks WHERE investigation_id=?", (inv2,))
        sh = db.one("SELECT status FROM shipments WHERE id='SHP-1142'")
        say(f"{inv2}: re-checked {row['outcome']}. " + (f"Task for a person: \"{task['title']}\"." if task else ""))
        say(f"Shipment SHP-1142 is still {sh['status']}: releasing is human-only.")
    n_mail = db.one("SELECT COUNT(*) AS n FROM actions WHERE kind IN ('request_supplier_documents',"
                    "'send_supplier_reminder') AND status='COMPLETED'")["n"]
    say(f"Done. Emails the agent sent: {n_mail} (both to the contact on file). Human actions during the run: 0.")
    db.close()
    return 0


def _llm_check() -> int:
    """One small JSON-mode call. Run this first after adding LLM_API_KEY / LLM_MODEL to .env."""
    from pydantic import BaseModel

    from .llm import LLMClient, LLMError, Usage

    class Ping(BaseModel):
        status: str
        echo: str

    async def go():
        s = load_settings()
        client = LLMClient(s)
        try:
            u = Usage()
            print(f"chain: {' -> '.join(client.chain) or '(none)'}")
            r = await client.complete_json(system="Return JSON only.",
                                           user='Return {"status": "ok", "echo": "QCOGate"} exactly.',
                                           schema=Ping, usage=u, max_calls=6, max_cost=0.05,
                                           on_event=lambda t, d: print(f"  {t}: {d}"))
            print(f"OK: backend={s.llm_backend} served by {r.model or s.llm_model} -> {r.data.model_dump()} "
                  f"(calls={u.calls}, tokens in/out={u.input_tokens}/{u.output_tokens})")
            return 0
        except LLMError as exc:
            print(f"LLM check FAILED: {exc}")
            return 1
        finally:
            await client.aclose()
    return asyncio.run(go())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="qcogate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ms = sub.add_parser("make-samples")
    ms.add_argument("names", nargs="*", default=list(SCENARIOS))
    sub.add_parser("run-once")
    av = sub.add_parser("audit-verify")
    av.add_argument("--expected-head")
    sub.add_parser("llm-check", help="one small test call: confirms key, model and JSON mode")
    sub.add_parser("llm-models", help="list the model IDs your LLM key can use (OpenAI-compatible /models)")
    dm = sub.add_parser("demo", help="one trigger, hands off: runs the full demo against the running server")
    dm.add_argument("--pause", type=float, default=5.0)
    dm.add_argument("--walkaway", action="store_true",
                    help="hold, ask, one reminder, escalate and stop, then a late corrected reply (needs short timers)")
    sub.add_parser("followup-once", help="run one follow-up pass (reminder / escalation) now")
    ss = sub.add_parser("send-sample", help="email a demo shipment into the sandbox inbox "
                                            "(SMTP to the sandbox, or the folder inbox without Docker)")
    ss.add_argument("name", choices=list(SCENARIOS))
    sub.add_parser("demo-watch-setup", help="move the Second Order out of the registry so the watcher demo can re-add it")
    sub.add_parser("regulation-drop", help="drop the staged Second Order into regulatory_data/incoming/")
    sub.add_parser("watch-once", help="run one regulation-watcher pass and wait for re-evaluations")
    dw = sub.add_parser("date-watch-once", help="run one date scan (QCO dates reached, licences expiring) and wait")
    dw.add_argument("--as-of", help="evaluate as of this date, YYYY-MM-DD (default: today)")
    dw.add_argument("--apply", action="store_true", help="take the real actions (default is a dry run)")
    dw.add_argument("--allow-future", action="store_true",
                    help="with --apply: allow a future --as-of (sandbox demos only)")
    imp = sub.add_parser("import-fmcs", help="convert the saved BIS FMCS licensee HTML into a registry snapshot")
    imp.add_argument("html")
    imp.add_argument("--retrieved", required=True, help="retrieval date, e.g. 2026-11-28")
    tr = sub.add_parser("trap-run")
    tr.add_argument("--label", default="local", help="results go to tests/trap-pack/results-<label>.json")
    tr.add_argument("--delay", type=float, default=4.0, help="seconds between traps (free-tier rate limits)")
    tr.add_argument("--overwrite", action="store_true", help="replace an existing results-<label>.json")
    sv = sub.add_parser("serve")
    sv.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    if args.cmd == "make-samples":
        s = load_settings()
        for n in args.names:
            if n not in SCENARIOS:
                print(f"unknown scenario {n}; choose from {list(SCENARIOS)}", file=sys.stderr)
                return 2
            print(write_email(n, s.inbox_folder))
        return 0
    if args.cmd == "run-once":
        return _run_once()
    if args.cmd == "audit-verify":
        app = build_app()
        r = app.audit.verify(args.expected_head)
        print(json.dumps({"ok": r.ok, "checked": r.checked, "head": r.head, "error": r.error,
                          "broken_at_seq": r.broken_at_seq}, indent=2))
        return 0 if r.ok else 1
    if args.cmd == "llm-check":
        return _llm_check()
    if args.cmd == "demo":
        return _walkaway() if args.walkaway else _demo(args.pause)
    if args.cmd == "followup-once":
        async def go_fo():
            app = build_app()
            try:
                for r in await app.followup.scan_once():
                    print(json.dumps({k: r.get(k) for k in ("kind", "status", "policy_rule", "policy_reason")}))
            finally:
                await app.llm.aclose()
                app.db.close()
        asyncio.run(go_fo())
        return 0
    if args.cmd == "llm-models":
        import httpx
        s = load_settings()
        if not s.llm_api_key:
            print("LLM_API_KEY is not set in .env")
            return 1
        try:
            r = httpx.get(s.llm_base_url.rstrip("/") + "/models",
                          headers={"Authorization": f"Bearer {s.llm_api_key}"}, timeout=20)
        except httpx.HTTPError as exc:
            print(f"request failed: {type(exc).__name__}")
            return 1
        if r.status_code != 200:
            print(f"HTTP {r.status_code}: {r.text[:300].replace(s.llm_api_key, '***')}")  # never echo the key
            return 1
        ids = sorted(m.get("id", "").removeprefix("models/") for m in r.json().get("data", []))
        print("\n".join(i for i in ids if "flash" in i) or "\n".join(ids))
        return 0
    if args.cmd == "send-sample":
        from .samples import build_email
        s = load_settings()
        raw, _ = build_email(args.name, to_addr=s.imap_user)
        where = _deliver_email(s, args.name, raw)
        via = f"into the folder inbox: {where}" if where else f"via {s.smtp_host}:{s.smtp_port}"
        print(f"sent '{args.name}' to {s.imap_user} {via}; the inbox watcher picks it up within {s.poll_interval_s}s")
        return 0
    if args.cmd in ("demo-watch-setup", "regulation-drop"):
        s = load_settings()
        name = "so5624e_2026_second_order.json"
        staged = s.regulatory_dir / "staged" / name
        if args.cmd == "demo-watch-setup":
            src = next((p for p in (s.regulatory_dir / "qcos").glob("*.json")
                        if json.loads(p.read_text(encoding="utf-8")).get("qco_id") == "SO5624E-2026"), None)
            if src is None:
                print("already staged" if staged.exists() else "Second Order record not found")
                return 0
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(staged))  # works across Docker volume mounts
            print(f"staged {name}: the registry now has only S.O. 219(E) (as before 13 Oct 2026)")
        else:
            (s.regulatory_dir / "incoming").mkdir(parents=True, exist_ok=True)
            if staged.exists():
                shutil.move(str(staged), str(s.regulatory_dir / "incoming" / name))
            else:  # pristine committed copy of the curated Second Order record
                shutil.copyfile(s.regulatory_dir / "demo" / name, s.regulatory_dir / "incoming" / name)
            print(f"dropped {name} into incoming/; the watcher picks it up on its next pass")
        return 0
    if args.cmd == "watch-once":
        async def go():
            app = build_app()
            try:
                started = await app.watcher.poll_once()
                for inv in started:
                    await app.investigator.wait(inv)
                    row = app.db.one("SELECT id, shipment_id, outcome, state FROM investigations WHERE id=?", (inv,))
                    print(json.dumps(row))
                print(f"{len(started)} re-evaluation(s)")
            finally:
                await app.llm.aclose()
                app.db.close()
        asyncio.run(go())
        return 0
    if args.cmd == "date-watch-once":
        from datetime import date as _date
        try:
            as_of = _date.fromisoformat(args.as_of) if args.as_of else None
        except ValueError:
            print("--as-of must be YYYY-MM-DD", file=sys.stderr)
            return 2

        if args.apply and as_of and as_of > _date.today() and not args.allow_future:
            print(f"Refusing to take real actions as of a FUTURE date ({as_of}): holds, tasks and emails would be "
                  "based on a date that has not happened. Use a sandbox data dir and add --allow-future, or drop "
                  "--apply for a dry run.", file=sys.stderr)
            return 2

        async def go_dw():
            app = build_app()
            try:
                if not args.apply:
                    for line in await app.datewatch.scan_once(as_of, dry_run=True) or ["nothing would fire"]:
                        print(line)
                    print("(dry run: nothing was done or recorded; add --apply to act)")
                    return
                fired = await app.datewatch.scan_once(as_of)
                for item in fired:
                    if item.startswith("INV-"):
                        await app.investigator.wait(item)
                        row = app.db.one("SELECT id, shipment_id, trigger, outcome, state FROM investigations WHERE id=?",
                                         (item,))
                        acts = app.db.query("SELECT kind, status FROM actions WHERE investigation_id=?", (item,))
                        print(json.dumps({**row, "actions": acts}))
                    else:
                        print(item)
                print(f"{len(fired)} date trigger(s) fired")
            finally:
                await app.llm.aclose()
                app.db.close()
        asyncio.run(go_dw())
        return 0
    if args.cmd == "import-fmcs":
        from .fmcs_import import import_fmcs
        out = import_fmcs(args.html, args.retrieved, load_settings().regulatory_dir / "licensees")
        print(out)
        return 0
    if args.cmd == "trap-run":
        from .config import REPO_ROOT
        existing = REPO_ROOT / "tests" / "trap-pack" / f"results-{args.label}.json"
        if existing.exists() and not args.overwrite:     # committed runs must never be replaced by accident
            print(f"Refusing to run: {existing} already exists. Choose another --label, or pass --overwrite to "
                  "replace it.", file=sys.stderr)
            return 2
        from .trap_runner import main as trap_main
        return trap_main(args.label, args.delay)
    if args.cmd == "serve":
        import uvicorn
        uvicorn.run("qcogate.api:api", host="127.0.0.1", port=args.port)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
