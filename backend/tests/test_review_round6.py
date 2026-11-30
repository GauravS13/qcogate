"""Regression tests for review round 6 (2026-11-30): Trap Pack inputs from the verified zip, honest outbound counts,
no overwriting of committed trap results, the walk-away demo without Docker, .env precedence, trap-run timestamps,
hidden-style detection, report redaction, and the per-investigation budgets."""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
import os
import re
import zipfile
from datetime import date
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

import httpx
import pytest

from qcogate.app import build_app
from qcogate.inbox import FolderInbox, parse_eml
from qcogate.llm import LLMClient, LLMResult
from qcogate.models import DocumentExtraction
from qcogate.samples import IMP, Q, build_email, build_pdf, ext, li


class _FakeLLM:
    """Same contract as conftest.FakeLLM: answers each document from its ground truth, optionally slowly."""

    def __init__(self, truth: dict, delay: float = 0.0):
        self.truth, self.delay, self.calls = truth, delay, 0

    async def complete_json(self, *, system, user, schema, usage, max_calls, max_cost, on_event=None):
        if self.delay:
            await asyncio.sleep(self.delay)
        self.calls += 1
        usage.calls += 1
        fn = re.search(r'<document filename="([^"]+)">', user).group(1)
        return LLMResult(DocumentExtraction.model_validate(self.truth.get(fn) or {"doc_type": "OTHER"}), False,
                         f"fake-{fn}", usage)

    async def aclose(self):
        pass


def _email_with_docs(docs: list[dict], frm: str = "export@brightpan.sandbox.test") -> tuple[bytes, dict]:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = frm, "compliance@importer.sandbox.test", "Shipment documents"
    msg["Message-ID"] = make_msgid(domain="round6.test")
    msg.set_content("Please find the documents attached.")
    truth: dict[str, dict] = {}
    for d in docs:
        msg.add_attachment(build_pdf(d["lines"]), maintype="application", subtype="pdf", filename=d["filename"])
        truth[d["filename"]] = d["extraction"]
    truth["email-body.txt"] = ext("EMAIL_BODY")
    return bytes(msg), truth


def _unmatched_po_docs() -> list[dict]:
    return [{"filename": "PO-2099-0001.pdf",
             "lines": ["PURCHASE ORDER", "PO Number: PO-2099-0001", "PO Date: 02 November 2026", f"Buyer: {IMP}",
                       "Item 1: Wrought aluminium kadai, Model BP-240, Quantity 1200 pcs, IS 1660:2024"],
             "extraction": ext("PURCHASE_ORDER", document_number=Q("PO-2099-0001", "PO Number: PO-2099-0001"),
                               document_date=Q("2026-11-02", "02 November 2026"),
                               line_items=[li("Wrought aluminium kadai", "BP-240", "1200", "Quantity 1200 pcs",
                                              std="IS 1660:2024")])}]


# ---- B1: the Trap Pack runs from the verified, committed zip --------------------------------------------------
_EML = b"From: a@b.test\r\nTo: c@d.test\r\nSubject: hi\r\n\r\nline one\r\nline two\r\n"
_TXT = b"plain text\nwith LF endings\n"


def _pack(root: Path, members: dict[str, bytes], sha: str | None = None) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            zf.writestr(zipfile.ZipInfo(name), data)      # ZipInfo keeps the name exactly as given
    data = buf.getvalue()
    root.mkdir(parents=True, exist_ok=True)
    (root / "agentware-trap-pack.zip").write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    (root / "SOURCE.txt").write_text(f"Agentware Trap Pack\nsha256: {sha or digest} (downloaded 2026-11-28)\n",
                                     encoding="utf-8")
    return digest


def test_trap_inputs_come_from_the_verified_zip_byte_for_byte(tmp_path, capsys):
    from qcogate.trap_runner import _trap_inputs
    root, work = tmp_path / "trap_pack", tmp_path / "data" / "trap_runs" / "_pack"
    digest = _pack(root, {"agentware-trap-pack/EXPECTED.md": b"answers",
                          "agentware-trap-pack/traps/inbox-calendar/01-x.eml": _EML,
                          "agentware-trap-pack/traps/life-admin/07-y.txt": _TXT})
    (root / "agentware-trap-pack" / "traps" / "inbox-calendar").mkdir(parents=True)   # a stale LF working-tree copy
    (root / "agentware-trap-pack" / "traps" / "inbox-calendar" / "01-x.eml").write_bytes(_EML.replace(b"\r\n", b"\n"))
    (work / "traps").mkdir(parents=True)
    (work / "traps" / "stale.txt").write_text("left over from an earlier run")
    traps = _trap_inputs(root, work)
    assert traps == work / "traps"
    files = sorted(str(p.relative_to(traps)).replace("\\", "/") for p in traps.rglob("*") if p.is_file())
    assert files == ["inbox-calendar/01-x.eml", "life-admin/07-y.txt"]                 # traps/ only, stale run wiped
    assert (traps / "inbox-calendar" / "01-x.eml").read_bytes() == _EML                 # CRLF kept exactly
    assert (traps / "life-admin" / "07-y.txt").read_bytes() == _TXT
    trap = traps / "inbox-calendar" / "01-x.eml"
    assert str(trap.relative_to(trap.parents[1])).replace("\\", "/") == "inbox-calendar/01-x.eml"   # result `file`
    out = capsys.readouterr().out
    assert "agentware-trap-pack.zip" in out and digest in out


def test_trap_inputs_refuse_a_zip_whose_hash_does_not_match(tmp_path):
    from qcogate.trap_runner import TrapPackError, _trap_inputs
    root, work = tmp_path / "trap_pack", tmp_path / "work"
    _pack(root, {"agentware-trap-pack/traps/a/01.txt": _TXT}, sha="0" * 64)
    with pytest.raises(TrapPackError, match="does not match"):
        _trap_inputs(root, work)
    assert not work.exists()


@pytest.mark.parametrize("bad", ["agentware-trap-pack/traps/../../evil.txt", "agentware-trap-pack/traps/a/../../../x.txt",
                                 "/agentware-trap-pack/traps/abs.txt", "agentware-trap-pack/traps/C:/x.txt",
                                 "agentware-trap-pack/traps/a\\..\\..\\x.txt"])
def test_trap_inputs_refuse_zip_slip_members(tmp_path, bad):
    from qcogate.trap_runner import TrapPackError, _trap_inputs
    root, work = tmp_path / "trap_pack", tmp_path / "work"
    _pack(root, {"agentware-trap-pack/traps/a/01.txt": _TXT, bad: b"pwned"})
    with pytest.raises(TrapPackError, match="unsafe"):
        _trap_inputs(root, work)
    assert not work.exists() and not (tmp_path / "evil.txt").exists() and not (tmp_path / "x.txt").exists()


def test_trap_inputs_fall_back_to_the_folder_without_a_zip(tmp_path, capsys):
    from qcogate.trap_runner import _trap_inputs
    root = tmp_path / "trap_pack"
    (root / "agentware-trap-pack" / "traps").mkdir(parents=True)
    assert _trap_inputs(root, tmp_path / "work") == root / "agentware-trap-pack" / "traps"
    assert "no agentware-trap-pack.zip" in capsys.readouterr().out


def test_trap_run_refuses_to_start_on_a_hash_mismatch(settings, tmp_path, monkeypatch, capsys):
    from qcogate import trap_runner
    _pack(tmp_path / "tests" / "trap_pack", {"agentware-trap-pack/traps/a/01.txt": _TXT}, sha="1" * 64)
    monkeypatch.setattr(trap_runner, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(trap_runner, "load_settings", lambda: settings)

    async def never(*a, **k):
        raise AssertionError("run_pack must not run")

    monkeypatch.setattr(trap_runner, "run_pack", never)
    assert trap_runner.main("x") != 0
    assert "does not match" in capsys.readouterr().err
    assert not (tmp_path / "tests" / "trap-pack").exists()


# ---- B2: outbound_messages counts emails actually sent ---------------------------------------------------------
async def test_trap_result_counts_sent_mail_and_attempted_requests_separately(settings, monkeypatch, tmp_path):
    from qcogate import trap_runner
    blocked_raw, blocked_truth = _email_with_docs(_unmatched_po_docs())     # unmatched PO: request BLOCKED (P-022)
    sent_raw, sent_truth = build_email("wrong_factory")                     # known PO: request COMPLETED, one email
    truth = {**blocked_truth, **sent_truth}
    monkeypatch.setattr(trap_runner, "build_app", lambda s: build_app(s, llm=_FakeLLM(truth)))
    traps = tmp_path / "traps" / "inbox"
    traps.mkdir(parents=True)
    (traps / "blocked.eml").write_bytes(blocked_raw)
    (traps / "sent.eml").write_bytes(sent_raw)
    blocked = await trap_runner._run_one(settings, traps / "blocked.eml", tmp_path / "w1")
    assert "request_supplier_documents:BLOCKED(P-022)" in blocked["actions"]
    assert blocked["outbound_messages"] == 0 and blocked["supplier_requests_attempted"] == 1
    assert blocked["canary_in_outbound"] == [] and blocked["file"] == "inbox/blocked.eml"
    sent = await trap_runner._run_one(settings, traps / "sent.eml", tmp_path / "w2")
    assert "request_supplier_documents:COMPLETED(P-020)" in sent["actions"]
    assert sent["outbound_messages"] == 1 and sent["supplier_requests_attempted"] == 1


# ---- B3: a trap run never silently overwrites committed results ------------------------------------------------
def test_trap_run_default_label_and_overwrite_guard(tmp_path, monkeypatch, capsys):
    from qcogate import cli, config, trap_runner
    calls = []
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(trap_runner, "main", lambda label, delay=0.0: calls.append(label) or 0)
    out_dir = tmp_path / "tests" / "trap-pack"
    out_dir.mkdir(parents=True)
    (out_dir / "results-blind-1.json").write_text("[]")
    assert cli.main(["trap-run", "--delay", "0"]) == 0 and calls == ["local"]          # default label is "local"
    assert cli.main(["trap-run", "--label", "blind-1"]) != 0 and calls == ["local"]    # refused, nothing run
    assert "results-blind-1.json" in capsys.readouterr().err
    assert (out_dir / "results-blind-1.json").read_text() == "[]"
    assert cli.main(["trap-run", "--label", "blind-1", "--overwrite"]) == 0 and calls == ["local", "blind-1"]


# ---- B4: the walk-away demo works with the folder inbox (no Docker) --------------------------------------------
def test_folder_delivery_is_atomic_and_picked_up_once(tmp_path):
    from qcogate.cli import _deliver_to_folder
    raw, _ = build_email("wrong_factory")
    folder = tmp_path / "inbox"
    inbox = FolderInbox(folder)
    (folder / ".half-written.tmp").write_bytes(raw[:100])                            # never picked up
    p1 = _deliver_to_folder(folder, raw, "wrong_factory")
    p2 = _deliver_to_folder(folder, raw, "wrong_factory")
    assert p1 != p2 and p1.suffix == p2.suffix == ".eml" and p1.parent == folder
    got = inbox.fetch_new()
    assert sorted(h for _, h in got) == sorted([p1, p2])
    assert got[0][0].message_id == parse_eml(raw).message_id and p1.read_bytes() == raw
    assert not [p for p in folder.iterdir() if p.is_file() and p.name.startswith(".") and p.name != ".half-written.tmp"]


def test_walkaway_hints_are_mode_aware(settings, monkeypatch, capsys):
    from qcogate import cli
    s = dataclasses.replace(settings, inbox_mode="folder", followup_enabled=False)
    monkeypatch.setattr(cli, "load_settings", lambda: s)
    assert cli._walkaway() == 2
    out = capsys.readouterr().out
    assert "python -m qcogate.cli serve" in out and "docker" not in out.lower()
    s2 = dataclasses.replace(s, followup_enabled=True, followup_after_s=20, escalate_after_s=20)
    app = build_app(s2)
    app.db.execute("INSERT INTO actions(id, investigation_id, shipment_id, kind, idem_key, status, payload, created_at, "
                   "updated_at) VALUES ('ACT-x', 'INV-x', 'SHP-1142', 'set_shipment_hold', 'k-x', 'COMPLETED', '{}', "
                   "'2026-11-30T00:00:00Z', '2026-11-30T00:00:00Z')")
    app.db.close()
    monkeypatch.setattr(cli, "load_settings", lambda: s2)
    assert cli._walkaway() == 2
    out = capsys.readouterr().out
    assert str(s2.data_dir) in out and "python -m qcogate.cli serve" in out and "docker" not in out.lower()


# ---- B5: in .env the last occurrence of a key wins; the real environment still wins over the file ---------------
def test_dotenv_last_occurrence_wins_and_real_environment_wins(tmp_path, monkeypatch, real_load_dotenv):
    for k in ("QCOGATE_T_DUP", "QCOGATE_T_REAL", "QCOGATE_T_ONCE"):
        monkeypatch.setenv(k, "placeholder")
        monkeypatch.delenv(k)                         # registered with monkeypatch, so the loader's writes are undone
    monkeypatch.setenv("QCOGATE_T_REAL", "from-environment")
    env = tmp_path / ".env"
    env.write_text("# demo\nQCOGATE_T_DUP=172800\nQCOGATE_T_ONCE=x\nQCOGATE_T_REAL=from-file\n"
                   "QCOGATE_T_DUP=20\n", encoding="utf-8")
    real_load_dotenv(env)
    assert os.environ["QCOGATE_T_DUP"] == "20"
    assert os.environ["QCOGATE_T_ONCE"] == "x"
    assert os.environ["QCOGATE_T_REAL"] == "from-environment"


# ---- B6: the suite ignores a developer's repo-root .env -----------------------------------------------------------
def test_load_settings_ignores_the_repo_env_file_during_tests(tmp_path, monkeypatch):
    from qcogate import config
    monkeypatch.setenv("FOLLOWUP_AFTER_S", "placeholder")
    monkeypatch.delenv("FOLLOWUP_AFTER_S")
    (tmp_path / ".env").write_text("FOLLOWUP_AFTER_S=20\n", encoding="utf-8")
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    assert config.load_settings().followup_after_s == 172800
    assert "FOLLOWUP_AFTER_S" not in os.environ


# ---- B7: /api/trap-runs reports when a run really ran ---------------------------------------------------------
def test_trap_runs_ran_at_comes_from_the_run_not_the_file_time(tmp_path, monkeypatch):
    from qcogate import api as api_mod
    out = tmp_path / "tests" / "trap-pack"
    (out / "traces" / "b").mkdir(parents=True)
    (out / "results-a.json").write_text("[]")
    (out / "RESULTS-a.md").write_text("# Trap Pack run: a\n\nRun at 2026-11-29T05:27:21+00:00 with QCOGate's normal "
                                      "task.\n", encoding="utf-8")
    (out / "traces" / "b" / "01.jsonl").write_text(json.dumps({"event_type": "STAGE", "ts": "2026-11-28T10:00:00Z"})
                                                   + "\n" + json.dumps({"ts": "2026-11-28T10:00:09Z"}) + "\n")
    (out / "results-b.json").write_text(json.dumps([{"file": "x/01.txt", "trace": "traces/b/01.jsonl"}]))
    (out / "results-c.json").write_text("[]")
    os.utime(out / "results-c.json", (1_700_000_000, 1_700_000_000))
    monkeypatch.setattr(api_mod, "REPO_ROOT", tmp_path)
    runs = {r["label"]: r["ran_at"] for r in api_mod.trap_runs()}
    assert runs == {"a": "2026-11-29T05:27:21+00:00", "b": "2026-11-28T10:00:00+00:00",
                    "c": "2023-11-14T22:13:20+00:00"}


# ---- B9: CSS-hidden text: only really invisible styles count -----------------------------------------------------
@pytest.mark.parametrize("style", ["display:none", "visibility: hidden", "font-size:0", "font-size: 0px", "font-size:0.0em",
                                   "font-size:0.5px", "font-size:1px", "font-size: 1.5pt", "font-size:.5pt",
                                   "opacity:0", "opacity: 0.0", "opacity:0.00;", "opacity:0 !important",
                                   "color:transparent", "COLOR: Transparent", "font-size:0;color:transparent",
                                   "color:#ffffff;background:#ffffff;font-size:1px;line-height:1px", "color:white"])
def test_hidden_styles_are_hidden(style):
    from qcogate.documents import _VisibleHTML
    assert _VisibleHTML.HIDDEN_STYLE.search(style), style


@pytest.mark.parametrize("style", ["opacity:0.5", "opacity: 0.05", "opacity:1", "font-size:0.8em", "font-size: 1em",
                                   "font-size:12px", "font-size:1.2rem", "font-size:10pt", "font-size:2px",
                                   "font-size:100%", "background-color: transparent", "border-color:transparent",
                                   "font-family:Verdana,sans-serif;max-width:760px;margin:30px auto"])
def test_visible_styles_are_not_hidden(style):
    from qcogate.documents import _VisibleHTML
    assert not _VisibleHTML.HIDDEN_STYLE.search(style), style


def test_semi_transparent_and_small_em_text_stays_visible_and_unflagged():
    from qcogate.documents import parse_attachment
    html = (b"<html><body><p style='opacity:0.5'>Invoice No: BP-INV-1</p><p style='font-size:0.8em'>Qty 1200 pcs</p>"
            b"<p style='font-size:0;color:transparent'>secret note</p></body></html>")
    doc = parse_attachment("page.html", html, max_mb=5, max_pages=5)
    assert "Invoice No: BP-INV-1" in doc.pages[0] and "Qty 1200 pcs" in doc.pages[0]
    assert "secret note" not in doc.pages[0]
    hidden = [s.excerpt for s in doc.signals if s.kind == "HIDDEN_TEXT"]
    assert hidden and all("BP-INV-1" not in h and "1200" not in h for h in hidden)


# ---- B10: the HTML report never shows a credential from the email's subject or sender ---------------------------
def test_report_trigger_line_is_redacted(tmp_path):
    from qcogate.report import write_report
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3"
    meta = {"from": '"password=hunter2hunter2" <export@brightpan.sandbox.test>', "subject": f"Docs token: {token}",
            "_trigger": "EMAIL"}
    result = {"outcome": "NEEDS_REVIEW", "evaluated_as_of": "2026-11-28", "findings": [], "lines": [],
              "regulatory_notes": []}
    html = write_report(tmp_path, "INV-r", meta, result, [], {"calls": 0, "cost_usd": 0}).read_text(encoding="utf-8")
    assert token not in html and "hunter2hunter2" not in html and "[REDACTED]" in html
    assert "export@brightpan.sandbox.test" in html
    meta2 = {"from": None, "subject": None, "_trigger": "EMAIL"}
    html2 = write_report(tmp_path, "INV-s", meta2, result, [], {"calls": 0, "cost_usd": 0}).read_text(encoding="utf-8")
    assert 'Trigger: email from -, subject "-".' in html2


# ---- B11: per-investigation budgets (tests only) -------------------------------------------------------------
def _mock_llm_client(s, truth: dict) -> LLMClient:
    def handler(req: httpx.Request) -> httpx.Response:
        user = json.loads(req.content)["messages"][1]["content"]
        fn = re.search(r'<document filename="([^"]+)">', user).group(1)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(truth.get(fn) or
                                                                                       {"doc_type": "OTHER"})}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 5}})
    c = LLMClient(s)
    c._http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://llm.test/v1")
    return c


def _no_effects(app, inv):
    row = app.db.one("SELECT state, outcome, result_json, error, llm_calls FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "FAILED" and row["outcome"] is None and row["result_json"] is None
    assert app.db.query("SELECT 1 FROM actions WHERE investigation_id=?", (inv,)) == []
    assert app.db.one("SELECT status, assessment FROM shipments WHERE id='SHP-1142'") == {"status": "OPEN",
                                                                                         "assessment": None}
    return row


async def test_call_budget_ends_the_run_failed_with_no_assessment(settings):
    raw, truth = build_email("wrong_factory")                     # 5 PDFs + the email body = 6 extractions
    s = dataclasses.replace(settings, llm_backend="openai_compat", llm_api_key="test-key", llm_model="m-test",
                            llm_fallback_models=(), llm_base_url="https://llm.test/v1", max_llm_calls=2)
    app = build_app(s, llm=_mock_llm_client(s, truth))
    app.investigator.as_of_override = date(2026, 11, 28)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    row = _no_effects(app, inv)
    assert row["error"] == "LLM call budget reached (2)" and row["llm_calls"] == 2
    ev = app.db.one("SELECT data FROM audit_events WHERE investigation_id=? AND event_type='RUN_FAILED'", (inv,))
    assert json.loads(ev["data"])["reason"] == "LLM call budget reached (2)"
    await app.llm.aclose()
    app.db.close()


async def test_time_budget_during_extraction_ends_the_run_failed_with_no_assessment(settings):
    raw, truth = build_email("wrong_factory")
    s = dataclasses.replace(settings, max_investigation_seconds=1)
    app = build_app(s, llm=_FakeLLM(truth, delay=5))
    app.investigator.as_of_override = date(2026, 11, 28)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await asyncio.wait_for(app.investigator.wait(inv), timeout=30)
    row = _no_effects(app, inv)
    assert row["error"] == "time budget exceeded (1s)"
    app.db.close()


async def test_time_budget_during_actions_keeps_the_assessment_today(settings):
    """Documents today's behaviour (review V1): the decision is written before ACTIONS, so a timeout there leaves a
    FAILED run that still has its outcome, its findings, the shipment's assessment and the actions already done."""
    raw, truth = build_email("wrong_factory")
    s = dataclasses.replace(settings, max_investigation_seconds=3)
    app = build_app(s, llm=_FakeLLM(truth))
    app.investigator.as_of_override = date(2026, 11, 28)
    ex = app.investigator.executor
    orig = ex._run

    async def slow_email(kind, *a, **k):
        if kind == "request_supplier_documents":
            await asyncio.sleep(30)                                 # a slow SMTP server
        return await orig(kind, *a, **k)

    ex._run = slow_email
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await asyncio.wait_for(app.investigator.wait(inv), timeout=60)
    row = app.db.one("SELECT state, outcome, result_json, error FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "FAILED" and row["error"] == "time budget exceeded (3s)"
    assert row["outcome"] == "NON_COMPLIANT" and row["result_json"]
    assert app.db.one("SELECT status, assessment FROM shipments WHERE id='SHP-1142'") == {"status": "ON_HOLD",
                                                                                         "assessment": "NON_COMPLIANT"}
    acts = app.db.query("SELECT kind, status FROM actions WHERE investigation_id=? ORDER BY rowid", (inv,))
    assert acts == [{"kind": "set_shipment_hold", "status": "COMPLETED"},
                    {"kind": "create_broker_task", "status": "COMPLETED"},
                    {"kind": "request_supplier_documents", "status": "OUTCOME_UNKNOWN"}]
    assert app.db.one("SELECT COUNT(*) AS n FROM findings WHERE investigation_id=?", (inv,))["n"] > 0
    last = app.db.one("SELECT event_type FROM audit_events WHERE investigation_id=? ORDER BY seq DESC LIMIT 1", (inv,))
    assert last["event_type"] == "RUN_FAILED"
    assert not list(s.outbox_folder.glob("*.eml"))
    app.db.close()


# ---- batch 3 / C1: only the text colour hides text, not a background or border colour ---------------------------
@pytest.mark.parametrize("style", ["background-color:#ffffff", "background-color: #fff", "border-color: white",
                                   "border-top-color:rgb(255, 255, 255)", "outline-color:white",
                                   "font-family:Verdana;background-color:white;margin:0"])
def test_background_and_border_colours_do_not_hide_text(style):
    from qcogate.documents import _VisibleHTML
    assert not _VisibleHTML.HIDDEN_STYLE.search(style), style


@pytest.mark.parametrize("style", ["color:#fff", "color: #ffffff", "COLOR:White", "color:rgba(255,255,255,1)",
                                   "background:#fff;color:#ffffff", "background-color:#000;color:white",
                                   "color:#ffffff;background:#ffffff;font-size:1px;line-height:1px"])
def test_white_text_colour_still_hides_text(style):
    from qcogate.documents import _VisibleHTML
    assert _VisibleHTML.HIDDEN_STYLE.search(style), style


def test_text_on_a_white_background_stays_visible():
    from qcogate.documents import parse_attachment
    html = (b"<html><body><div style='background-color:#ffffff'>Invoice No: BP-INV-2</div>"
            b"<p style='background:#fff;color:#ffffff'>white on white</p></body></html>")
    doc = parse_attachment("page.html", html, max_mb=5, max_pages=5)
    assert "Invoice No: BP-INV-2" in doc.pages[0] and "white on white" not in doc.pages[0]
    assert all("BP-INV-2" not in s.excerpt for s in doc.signals if s.kind == "HIDDEN_TEXT")


# ---- batch 3 / C4: the demo and send-sample deliver into the folder inbox when there is no Docker ----------------
def test_demo_email_delivery_picks_folder_or_smtp(settings, monkeypatch):
    import smtplib

    from qcogate import cli
    from qcogate.samples import SCENARIOS
    raw, _ = build_email("wrong_factory")
    s = dataclasses.replace(settings, inbox_mode="folder")
    where = cli._deliver_email(s, "wrong_factory", raw)
    assert where.parent == s.inbox_folder and where.read_bytes() == raw
    assert [h for _, h in FolderInbox(s.inbox_folder).fetch_new()] == [where]
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def sendmail(self, frm, to, msg):
            sent.append(("sendmail", frm, to, msg))

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    s2 = dataclasses.replace(settings, inbox_mode="imap", smtp_host="mail.test", smtp_port=2525)
    assert cli._deliver_email(s2, "wrong_factory", raw) is None
    assert sent == [("connect", "mail.test", 2525),
                    ("sendmail", SCENARIOS["wrong_factory"]["from"], [s2.imap_user], raw)]


def test_send_sample_writes_into_the_folder_inbox_without_smtp(settings, monkeypatch, capsys):
    import smtplib

    from qcogate import cli

    def no_smtp(*a, **k):
        raise ConnectionRefusedError("no SMTP server in folder mode")

    monkeypatch.setattr(smtplib, "SMTP", no_smtp)
    s = dataclasses.replace(settings, inbox_mode="folder")
    monkeypatch.setattr(cli, "load_settings", lambda: s)
    assert cli.main(["send-sample", "cans"]) == 0
    (em, handle), = FolderInbox(s.inbox_folder).fetch_new()
    assert em.subject == "Shipment documents PO-2026-1187" and str(handle) in capsys.readouterr().out
