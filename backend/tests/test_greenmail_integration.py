"""Integration with the GreenMail sandbox (docker compose up -d greenmail). Skipped when GreenMail is not running."""
from __future__ import annotations

import dataclasses
import imaplib
import smtplib
import socket
import uuid

import pytest

from qcogate.actions import ActionExecutor
from qcogate.app import build_app
from qcogate.control import RunControl
from qcogate.inbox import ImapInbox
from qcogate.samples import build_email


def _up(port: int) -> bool:
    try:
        with socket.create_connection(("localhost", port), timeout=1):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not (_up(3025) and _up(3143)), reason="GreenMail not running")


def _count(user: str) -> int:
    with imaplib.IMAP4("localhost", 3143) as imap:
        imap.login(user, "sandbox")
        imap.select("INBOX")
        typ, data = imap.search(None, "ALL")
        return len(data[0].split()) if data and data[0] else 0


async def test_imap_trigger_and_smtp_supplier_request(settings):
    run = uuid.uuid4().hex[:8]
    inbox_user = f"compliance-{run}@importer.sandbox.test"     # unique mailboxes: no state leaks between runs
    supplier = f"compliance-{run}@brightpan.sandbox.test"
    raw, _ = build_email("wrong_factory", to_addr=inbox_user)
    with smtplib.SMTP("localhost", 3025, timeout=10) as s:
        s.sendmail("export@brightpan.sandbox.test", [inbox_user], raw)
    inbox = ImapInbox("localhost", 3143, inbox_user, "sandbox")
    new = inbox.fetch_new()
    assert len(new) == 1 and len(new[0][0].attachments) == 5
    inbox.ack(new[0][1])
    assert inbox.fetch_new() == []                             # acknowledged by UID

    s = dataclasses.replace(settings, mail_transport="smtp", smtp_host="localhost", smtp_port=3025)
    app = build_app(s)
    app.db.execute("UPDATE suppliers SET contact_email=?", (supplier,))
    ex = ActionExecutor(s, app.db, app.audit)
    ctl = RunControl("INV-it", app.killswitch)
    kw = dict(ctl=ctl, shipment_id="SHP-1142", outcome="NON_COMPLIANT",
              payload={"missing_items": ["BIS licence covering the manufacturing factory"]}, idem_parts={"it": run})
    first = await ex.execute("request_supplier_documents", **kw)
    second = await ex.execute("request_supplier_documents", **kw)
    assert first["status"] == "COMPLETED" and second.get("duplicate")
    assert _count(supplier) == 1                               # exactly one email, despite the repeat
    app.db.close()
