"""Inbox trigger. A new email with shipment documents starts an investigation, with no manual upload.

Sources:
- FolderInbox: *.eml files in INBOX_FOLDER, for tests and setups without Docker.
- ImapInbox: GreenMail sandbox (IMAP). Polled every POLL_INTERVAL_S seconds, an interval that is
  stated explicitly rather than presented as "real-time".
Messages are de-duplicated by Message-ID in SQLite (processed_messages).
"""
from __future__ import annotations

import email
import hashlib
import imaplib
from dataclasses import dataclass, field
from email import policy
from pathlib import Path


@dataclass
class InboundEmail:
    message_id: str
    from_addr: str
    subject: str
    date: str
    body_text: str
    attachments: list[tuple[str, bytes]] = field(default_factory=list)
    body_html: str = ""
    to_addr: str = ""
    auth_results: str = ""       # Authentication-Results headers added by the receiving server


def parse_eml(raw: bytes) -> InboundEmail:
    msg = email.message_from_bytes(raw, policy=policy.default)
    body = msg.get_body(preferencelist=("plain",))
    body_text = body.get_content() if body is not None else ""
    html_part = msg.get_body(preferencelist=("html",))
    body_html = html_part.get_content() if html_part is not None else ""
    atts: list[tuple[str, bytes]] = []
    for part in msg.iter_attachments():
        name = part.get_filename() or "attachment.bin"
        name = Path(name).name  # strip any path components from untrusted filenames
        atts.append((name, part.get_payload(decode=True) or b""))
    mid = (msg.get("Message-ID") or "").strip() or "sha256:" + hashlib.sha256(raw).hexdigest()[:32]
    return InboundEmail(message_id=mid, from_addr=str(msg.get("From", "")), subject=str(msg.get("Subject", "")),
                        date=str(msg.get("Date", "")), body_text=body_text, attachments=atts, body_html=body_html,
                        to_addr=str(msg.get("To", "")),
                        auth_results="; ".join(str(h) for h in (msg.get_all("Authentication-Results") or [])))


class FolderInbox:
    def __init__(self, folder: Path):
        self.folder = folder
        (folder / "processed").mkdir(parents=True, exist_ok=True)

    def fetch_new(self) -> list[tuple[InboundEmail, Path]]:
        return [(parse_eml(p.read_bytes()), p) for p in sorted(self.folder.glob("*.eml"))]

    def ack(self, handle: Path) -> None:
        handle.replace(self.folder / "processed" / handle.name)


class ImapInbox:
    def __init__(self, host: str, port: int, user: str, password: str):
        self.host, self.port, self.user, self.password = host, port, user, password

    def fetch_new(self) -> list[tuple[InboundEmail, bytes]]:
        out = []
        with imaplib.IMAP4(self.host, self.port) as imap:
            imap.login(self.user, self.password)
            imap.select("INBOX")
            typ, data = imap.uid("SEARCH", None, "UNSEEN")  # UIDs remain stable across sessions
            for uid in (data[0].split() if typ == "OK" and data and data[0] else []):
                typ, msg_data = imap.uid("FETCH", uid, "(BODY.PEEK[])")
                if typ == "OK" and msg_data and isinstance(msg_data[0], tuple):
                    out.append((parse_eml(msg_data[0][1]), uid))
        return out

    def ack(self, handle: bytes) -> None:
        with imaplib.IMAP4(self.host, self.port) as imap:
            imap.login(self.user, self.password)
            imap.select("INBOX")
            imap.uid("STORE", handle, "+FLAGS", "(\\Seen)")
