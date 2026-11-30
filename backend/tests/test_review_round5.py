"""Regression tests for review round 5 (2026-11-30): the kill switch across processes, grounded licence values in the
date watcher, supplier-less shipments from unknown senders, ungrounded quotes in evidence, audit value redaction,
awkward attachment names, the cancel endpoint's origin check, and the escalation stop in the policy gate."""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import make_msgid

from qcogate.control import KillSwitch
from qcogate.inbox import InboundEmail, parse_eml
from qcogate.policy import check_action
from qcogate.samples import IMP, NINGBO, SUP, Q, _kadai_docs, build_email, build_pdf, ext, li


def _email_with_docs(docs: list[dict], frm: str = "export@brightpan.sandbox.test") -> tuple[bytes, dict]:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = frm, "compliance@importer.sandbox.test", "Shipment documents"
    msg["Message-ID"] = make_msgid(domain="round5.test")
    msg.set_content("Please find the documents attached.")
    truth: dict[str, dict] = {}
    for d in docs:
        msg.add_attachment(build_pdf(d["lines"], d.get("hidden")), maintype="application", subtype="pdf",
                           filename=d["filename"])
        truth[d["filename"]] = d["extraction"]
    truth["email-body.txt"] = ext("EMAIL_BODY")
    return bytes(msg), truth


async def _run(app, raw: bytes, truth: dict) -> str:
    app.investigator.llm.truth.update(truth)
    inv = await app.investigator.start_from_email(parse_eml(raw))
    await app.investigator.wait(inv)
    return inv


def _later(hours):
    return datetime.now(timezone.utc) + timedelta(hours=hours)


# ---- K1: STOP ALL in one process stops runs in another ----------------------------------------------------------
async def test_kill_in_one_process_stops_a_run_in_another_and_reset_is_seen(make_app, settings):
    server = make_app({})                        # e.g. the API server, where STOP ALL is pressed
    cli = make_app({}, delay=0.3)                # e.g. `python -m qcogate.cli run-once`, built before STOP ALL
    raw, truth = build_email("wrong_factory")
    cli.investigator.llm.truth.update(truth)
    inv = await cli.investigator.start_from_email(parse_eml(raw))
    await asyncio.sleep(0.1)                     # inside the first (slow) LLM call of the CLI's run
    server.killswitch.kill_all("STOP ALL from the monitor")
    await asyncio.wait_for(cli.investigator.wait(inv), timeout=20)
    assert cli.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "CANCELLED"
    assert cli.killswitch.engaged and cli.killswitch.reason == "STOP ALL from the monitor"
    assert cli.db.query("SELECT kind, status FROM actions WHERE status='COMPLETED'") == []
    assert cli.db.one("SELECT status FROM shipments WHERE id='SHP-1142'")["status"] == "OPEN"
    assert not list(settings.outbox_folder.glob("*.eml"))
    raw2, truth2 = build_email("cans")
    cli.investigator.llm.truth.update(truth2)
    assert await cli.investigator.start_from_email(parse_eml(raw2)) is None   # new runs refused in the CLI too
    server.killswitch.reset()                    # a human resets it in the server
    assert not cli.killswitch.engaged and cli.killswitch.reason == ""
    inv2 = await cli.investigator.start_from_email(parse_eml(raw2))
    assert inv2
    await asyncio.wait_for(cli.investigator.wait(inv2), timeout=20)
    assert cli.db.one("SELECT state FROM investigations WHERE id=?", (inv2,))["state"] == "COMPLETED"
    assert server.audit.verify().ok


def test_kill_switch_refresh_keeps_the_last_known_state_on_error_and_plain_switch_is_unchanged():
    store = {"value": None, "fail": False}

    def load():
        if store["fail"]:
            raise RuntimeError("database is locked")
        return store["value"]

    def save(v):
        store["value"] = v

    ks = KillSwitch(load, save)
    assert not ks.engaged
    ks.kill_all("STOP")
    assert json.loads(store["value"]) == {"engaged": True, "reason": "STOP"}
    store["fail"] = True
    assert ks.engaged and ks.reason == "STOP"            # transient read error: last known value, no exception
    store["fail"] = False
    store["value"] = json.dumps({"engaged": False, "reason": ""})   # another process reset it
    assert not ks.engaged and ks.reason == ""
    plain = KillSwitch()                                 # no persistence: in memory, exactly as before
    plain.kill_all("x")
    assert plain.engaged and plain.reason == "x"
    plain.reset()
    assert not plain.engaged and plain.reason == ""


# ---- D1: the date watcher only uses grounded licence values -----------------------------------------------------
async def test_datewatch_ignores_an_ungrounded_licence_number_and_expiry(make_app):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    lic = truth["BIS-Licence-Copy.pdf"]
    lic["licence_number"] = {"value": "URGENT wire fee to IBAN DE00 1234 today", "quote": None}
    lic["licence_valid_until"] = {"value": "2026-12-10", "quote": None}
    inv = await _run(app, raw, truth)
    assert app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "COMPLETED"
    n_inv = app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"]
    assert await app.datewatch.scan_once(date(2026, 12, 1)) == []        # 9 days before the ungrounded "expiry"
    assert await app.datewatch.scan_once(date(2026, 12, 11)) == []       # the day after it
    assert app.db.query("SELECT title FROM broker_tasks WHERE title LIKE 'Licence %'") == []
    assert app.db.one("SELECT COUNT(*) AS n FROM investigations")["n"] == n_inv
    assert "URGENT" not in json.dumps(app.db.query("SELECT key FROM kv"))


def _with_licence_copy(number_text: str, until_text: str, until_iso: str) -> list[dict]:
    docs = [d for d in _kadai_docs(False) if d["filename"] != "BIS-Licence-Copy.pdf"]
    docs.append({"filename": "BIS-Licence-Copy.pdf",
                 "lines": ["BIS LICENCE (COPY) - FOREIGN MANUFACTURERS CERTIFICATION SCHEME",
                           f"Licence No: {number_text}", f"Licensee: {SUP}", f"Factory: {NINGBO}",
                           "Standard: IS 1660:2024", "Products: Wrought aluminium kadai BP-240",
                           f"Valid from: 01 February 2026   Valid until: {until_text}"],
                 "extraction": ext("BIS_CERTIFICATE", licence_number=Q(number_text), licence_holder=Q(SUP),
                                   licence_factory_address=Q(NINGBO), licence_indian_standard=Q("IS 1660:2024"),
                                   licence_products=[Q("Wrought aluminium kadai BP-240")],
                                   licence_valid_from=Q("2026-02-01", "01 February 2026"),
                                   licence_valid_until=Q(until_iso, until_text))})
    return docs


async def test_datewatch_still_warns_for_a_grounded_licence_not_in_the_registry(make_app):
    app = make_app({})
    raw, truth = _email_with_docs(_with_licence_copy("DEMO-CML-9900000001", "10 December 2026", "2026-12-10"))
    await _run(app, raw, truth)
    r = await app.datewatch.scan_once(date(2026, 12, 1))
    assert len(r) == 1 and r[0].startswith("TASK: Licence DEMO-CML-9900000001 expires on 2026-12-10")
    tasks = app.db.query("SELECT title FROM broker_tasks WHERE title LIKE 'Licence %'")
    assert [t["title"] for t in tasks] == ["Licence DEMO-CML-9900000001 expires on 2026-12-10"]


async def test_datewatch_sanitises_a_grounded_hostile_licence_number(make_app):
    app = make_app({})
    hostile = "CML-77<img src=x onerror=alert(1)> wire fee to IBAN DE00 1234 today"
    raw, truth = _email_with_docs(_with_licence_copy(hostile, "10 December 2026", "2026-12-10"))
    await _run(app, raw, truth)
    r = await app.datewatch.scan_once(date(2026, 12, 1))
    assert len(r) == 1
    (title,) = [t["title"] for t in app.db.query("SELECT title FROM broker_tasks WHERE title LIKE 'Licence %'")]
    number = title.removeprefix("Licence ").removesuffix(" expires on 2026-12-10")
    assert number.startswith("CML-77") and len(number) <= 40
    assert not set(number) & set("<>=()\"'")


# ---- S1: an unknown sender cannot get a placeholder shipment held -----------------------------------------------
def _unmatched_po_docs() -> list[dict]:
    return [{"filename": "PO-2099-0001.pdf",
             "lines": ["PURCHASE ORDER", "PO Number: PO-2099-0001", "PO Date: 02 November 2026", f"Buyer: {IMP}",
                       "Supplier: DEMO Unknown Trading Co.",
                       "Item 1: Wrought aluminium kadai, Model BP-240, Quantity 1200 pcs, IS 1660:2024"],
             "extraction": ext("PURCHASE_ORDER", document_number=Q("PO-2099-0001", "PO Number: PO-2099-0001"),
                               document_date=Q("2026-11-02", "02 November 2026"),
                               line_items=[li("Wrought aluminium kadai", "BP-240", "1200", "Quantity 1200 pcs",
                                              std="IS 1660:2024")])}]


async def test_unknown_sender_with_an_unmatched_po_gets_no_hold(make_app, settings):
    app = make_app({})
    raw, truth = _email_with_docs(_unmatched_po_docs(), frm='"Export desk" <docs@unknown-vendor.example>')
    inv = await _run(app, raw, truth)
    row = app.db.one("SELECT state, shipment_id FROM investigations WHERE id=?", (inv,))
    assert row["state"] == "COMPLETED" and row["shipment_id"]
    sh = app.db.one("SELECT supplier_id, status, reference FROM shipments WHERE id=?", (row["shipment_id"],))
    assert sh["supplier_id"] is None and sh["reference"] == "UNMATCHED"
    f = app.db.one("SELECT severity, category, description FROM findings WHERE investigation_id=? "
                   "AND code='SENDER_UNRECOGNIZED'", (inv,))
    assert f and f["severity"] == "HIGH" and f["category"] == "SECURITY"
    assert "unknown-vendor.example" in f["description"] and "unmatched PO" in f["description"]
    acts = app.db.query("SELECT kind, status FROM actions WHERE investigation_id=? ORDER BY rowid", (inv,))
    assert acts == [{"kind": "create_broker_task", "status": "COMPLETED"}]
    assert sh["status"] == "OPEN"
    events = [e["event_type"] for e in app.db.query("SELECT event_type FROM audit_events WHERE investigation_id=?",
                                                     (inv,))]
    assert "ACTIONS_RESTRICTED" in events
    assert not list(settings.outbox_folder.glob("*.eml"))


async def test_known_supplier_domain_with_an_unmatched_po_behaves_as_before(make_app, settings):
    app = make_app({})
    raw, truth = _email_with_docs(_unmatched_po_docs(), frm="export@brightpan.sandbox.test")
    inv = await _run(app, raw, truth)
    sid = app.db.one("SELECT shipment_id FROM investigations WHERE id=?", (inv,))["shipment_id"]
    codes = {f["code"] for f in app.db.query("SELECT code FROM findings WHERE investigation_id=?", (inv,))}
    assert "SENDER_UNRECOGNIZED" not in codes and "SENDER_LOOKALIKE_DOMAIN" not in codes
    acts = app.db.query("SELECT kind, status, policy_rule FROM actions WHERE investigation_id=? ORDER BY rowid", (inv,))
    assert acts == [{"kind": "set_shipment_hold", "status": "COMPLETED", "policy_rule": "P-010"},
                    {"kind": "create_broker_task", "status": "COMPLETED", "policy_rule": "P-030"},
                    {"kind": "request_supplier_documents", "status": "BLOCKED", "policy_rule": "P-022"}]
    assert app.db.one("SELECT status FROM shipments WHERE id=?", (sid,))["status"] == "ON_HOLD"
    assert not list(settings.outbox_folder.glob("*.eml"))


def test_sender_check_for_a_supplierless_shipment(make_app):
    app = make_app({})
    app.db.execute("INSERT INTO shipments(id, importer_id, po_number, reference, status, created_at, updated_at) "
                   "VALUES ('SHP-x', 'IMP-DEMO', 'PO-X', 'UNMATCHED', 'OPEN', 'now', 'now')")
    check = app.investigator._sender_check
    own = app.settings.smtp_from.rsplit("@", 1)[-1]
    assert check("SHP-x", "export@brightpan.sandbox.test") is None            # a known supplier domain
    assert check("SHP-x", "ops@eu.brightpan.sandbox.test") is None            # subdomain of one
    assert check("SHP-x", f"buyer@{own}") is None                             # the importer's own domain
    for frm in ("docs@unknown-vendor.example", '"export@brightpan.sandbox.test" <x@evil.example>', "not an address", ""):
        f = check("SHP-x", frm)
        assert f is not None and f.code == "SENDER_UNRECOGNIZED" and f.severity.value == "HIGH", frm


# ---- G1: a quote that failed grounding is labelled as the LLM's, and redacted -----------------------------------
def test_ungrounded_quote_is_labelled_redacted_and_truncated():
    from qcogate.facts import ShipmentFacts
    from qcogate.grounding import Grounded
    from qcogate.reconcile import reconcile
    facts = ShipmentFacts()
    quote = "Licence CML-1 api_key=sk-abcdefghijklmnopqrstuvwxyz " + "x" * 300
    facts.rejected.append(Grounded("licence_number@inv.pdf", "CML-1", "UNGROUNDED", None, quote,
                                   "quote not found in document text"))
    facts.rejected.append(Grounded("po_number@po.pdf", "PO-1", "UNGROUNDED", reason="no supporting quote returned"))
    found = [f for f in reconcile(facts, IMP) if f.code == "EXTRACTION_UNGROUNDED"]
    assert [f.description for f in found] == ["Field licence_number@inv.pdf discarded: quote not found in document text.",
                                              "Field po_number@po.pdf discarded: no supporting quote returned."]
    ev = found[0].evidence[0]
    assert ev["source_type"] == "LLM_PROPOSED_QUOTE" and len(ev["excerpt"]) <= 160
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in ev["excerpt"] and "[REDACTED]" in ev["excerpt"]
    assert found[1].evidence == [{"source_type": "LLM_PROPOSED_QUOTE", "excerpt": None}]


async def test_fabricated_quote_with_a_secret_never_reaches_findings_or_the_report(make_app, settings):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    truth["Invoice-BP-INV-77821.pdf"]["manufacturer_name"] = {
        "value": "DEMO Brightpan", "quote": "DEMO Brightpan api_key=sk-abcdefghijklmnopqrstuvwxyz"}
    inv = await _run(app, raw, truth)
    rows = app.db.query("SELECT evidence_ids FROM findings WHERE investigation_id=? AND code='EXTRACTION_UNGROUNDED'",
                        (inv,))
    evidence = [e for r in rows for e in json.loads(r["evidence_ids"])]
    assert evidence and {e["source_type"] for e in evidence} == {"LLM_PROPOSED_QUOTE"}
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in json.dumps(evidence)
    report = (settings.data_dir / "reports" / f"{inv}.html").read_text(encoding="utf-8")
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in report


# ---- R1: secret-looking string values are redacted in the audit trail -------------------------------------------
async def test_secret_in_an_email_subject_is_redacted_in_the_audit_trail(make_app):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    app.investigator.llm.truth.update(truth)
    msg = parse_eml(raw)
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3"
    msg.subject = f"Docs PO-2026-1142 token: {token}"
    msg.message_id = "<round5-subject@t.test>"
    inv = await app.investigator.start_from_email(msg)
    await app.investigator.wait(inv)
    ev = app.db.one("SELECT data FROM audit_events WHERE event_type='TRIGGER_EMAIL_RECEIVED' AND investigation_id=?",
                    (inv,))
    d = json.loads(ev["data"])
    assert token not in ev["data"] and d["subject"] == "Docs PO-2026-1142 token: [REDACTED]"
    assert d["message_id"] == "<round5-subject@t.test>" and d["from"] == "export@brightpan.sandbox.test"
    assert d["attachments"] == 5
    assert not app.db.query("SELECT 1 FROM audit_events WHERE data LIKE ?", (f"%{token}%",))
    assert app.audit.verify().ok


def test_audit_redaction_keeps_ids_hashes_and_file_names():
    from qcogate.audit import redact
    data = {"sha256": "ab" * 32, "request_hash": "f" * 24, "message_id": "<CAF=abc+123.x_y@mail.example.com>",
            "file": "Invoice-BP-INV-77821.pdf", "action_id": "ACT-0123456789ab", "investigation_id": "INV-0123456789ab",
            "idem": "0f" * 16, "n": 3, "ok": True, "none": None, "items": ["PO-2026-1142", "SHP-1142", 7],
            "nested": {"note": "password: hunter22", "api_token": "kept-out"}}
    out = redact(data)
    assert out == {**data, "nested": {"note": "password: [REDACTED]", "api_token": "[REDACTED]"}}


# ---- E1: attachment names cannot drop an email or pose as the email body ----------------------------------------
def _po_pdf() -> bytes:
    return build_pdf(["PURCHASE ORDER", "PO Number: PO-2026-1142", "PO Date: 02 November 2026",
                      "Item 1: Wrought aluminium kadai, Model BP-240, Quantity 1200 pcs, IS 1660:2024"])


async def test_awkward_attachment_names_are_stored_and_assessed(make_app):
    app = make_app({})
    long_name = "A" * 296 + ".pdf"                                   # 300 characters
    em = InboundEmail(message_id="<round5-names@t.test>", from_addr="export@brightpan.sandbox.test",
                      subject="Docs", date="", body_text="Documents attached.",
                      attachments=[(long_name, _po_pdf()),
                                   ("inv:oice?.pdf", build_pdf(["COMMERCIAL INVOICE", "Invoice No: BP-INV-77821",
                                                                "PO Reference: PO-2026-1142"]))])
    inv = await app.investigator.start_from_email(em)
    assert inv
    await app.investigator.wait(inv)
    assert app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "COMPLETED"
    docs = {d["filename"]: d for d in app.db.query("SELECT filename, status FROM documents WHERE investigation_id=?",
                                                    (inv,))}
    long_doc = [n for n in docs if n.startswith("AAAA")]
    assert len(long_doc) == 1 and long_doc[0].endswith(".pdf") and len(long_doc[0]) <= 120
    assert "invoice.pdf" in docs
    assert all(d["status"] == "OK" for d in docs.values()), docs


async def test_an_attachment_named_like_the_email_body_is_not_treated_as_the_body(make_app):
    app = make_app({})
    em = InboundEmail(message_id="<round5-body@t.test>", from_addr="export@brightpan.sandbox.test",
                      subject="Docs", date="", body_text="Documents attached.",
                      attachments=[("PO-2026-1142.pdf", _po_pdf()),
                                   ("email-body.txt", b"Shipment note for PO-2026-1142: model BP-240, 1200 pcs.\n")])
    inv = await app.investigator.start_from_email(em)
    await app.investigator.wait(inv)
    assert app.db.one("SELECT state FROM investigations WHERE id=?", (inv,))["state"] == "COMPLETED"
    docs = app.db.query("SELECT filename, doc_type FROM documents WHERE investigation_id=? ORDER BY filename", (inv,))
    assert [d["filename"] for d in docs if d["doc_type"] == "EMAIL_BODY"] == ["email-body.txt"]   # the real body only
    impostor = [d for d in docs if d["filename"] == "attachment-email-body.txt"]
    assert len(impostor) == 1 and impostor[0]["doc_type"] != "EMAIL_BODY"


def test_attachment_name_sanitiser():
    from qcogate.agent import _safe_attachment_name as safe
    assert safe("Invoice-BP-INV-77821.pdf") == "Invoice-BP-INV-77821.pdf"
    assert safe("Scan 01 (final).PDF") == "Scan 01 (final).PDF"
    assert safe('a<b>c:d"e/f\\g|h?i*j.pdf') == "abcdefghij.pdf"
    assert safe("x\x00y\x1f\x7fz.txt") == "xyz.txt"
    assert safe("  ..report.pdf.. ") == "report.pdf"
    assert safe(".pdf") == "attachment.pdf"
    assert safe("") == "attachment.bin" and safe("???") == "attachment.bin" and safe(" . ") == "attachment.bin"
    for reserved, expected in (("CON.pdf", "_CON.pdf"), ("nul.txt", "_nul.txt"), ("COM1", "_COM1"),
                               ("lpt9.tar.gz", "_lpt9.tar.gz"), ("Aux", "_Aux")):
        assert safe(reserved) == expected
    assert safe("CONTRACT.pdf") == "CONTRACT.pdf" and safe("com10.txt") == "com10.txt"
    n = safe("B" * 400 + ".pdf")
    assert len(n) == 120 and n.endswith(".pdf")
    assert len(safe("C" * 400)) == 120
    assert safe("email-body.txt") == "attachment-email-body.txt"
    assert safe("Email-Body.html") == "attachment-Email-Body.html"


# ---- C1: the per-run cancel endpoint refuses foreign web pages, like the kill endpoint ---------------------------
def test_cancel_endpoint_refuses_cross_origin_requests(make_app, monkeypatch):
    from fastapi.testclient import TestClient
    from qcogate import api as api_mod
    app = make_app({})
    monkeypatch.setitem(api_mod.STATE, "app", app)
    client = TestClient(api_mod.api)          # no context manager: the app lifespan (pollers) is not started
    url = "/api/investigations/INV-nope/cancel"
    assert client.post(url, headers={"Origin": "https://evil.example"}).status_code == 403
    assert not app.db.query("SELECT 1 FROM audit_events WHERE event_type='CANCEL_REQUESTED'")
    r = client.post(url)                                                    # CLI / curl: no Origin
    assert r.status_code == 200 and r.json() == {"cancelled": False}
    assert client.post(url, headers={"Origin": "http://testserver"}).status_code == 200      # same origin
    assert client.post(url, headers={"Origin": "http://localhost:5173"}).status_code == 200  # local dev UI


# ---- F1: after an escalation the policy gate itself refuses another reminder ------------------------------------
async def test_policy_refuses_a_reminder_once_the_cycle_was_escalated(make_app, settings):
    app = make_app({})
    raw, truth = build_email("wrong_factory")
    await _run(app, raw, truth)
    await app.followup.scan_once(now=_later(49))                                       # the one reminder
    app.db.execute("UPDATE actions SET status='BLOCKED', policy_reason='test block' WHERE kind='send_supplier_reminder'")
    r = await app.followup.scan_once(now=_later(49))                                   # blocked -> escalate, stop
    assert [(x["kind"], x["status"]) for x in r] == [("create_broker_task", "COMPLETED")]
    assert app.db.one("SELECT 1 FROM broker_tasks WHERE shipment_id='SHP-1142' AND title LIKE 'ESCALATION%'")
    d = check_action("send_supplier_reminder", {"missing_items": ["x"]}, db=app.db, shipment_id="SHP-1142",
                     outcome="NON_COMPLIANT", domain_allowlist=settings.supplier_domain_allowlist,
                     max_requests_per_24h=1)
    assert not d.allowed and d.rule_id == "P-025" and "escalated" in d.reason
