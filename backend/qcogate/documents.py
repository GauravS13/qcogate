"""Document intake. All content is untrusted data and is never treated as instructions.

Checks: file signature, size and page limits, encrypted or scanned PDFs, hidden text (white or
tiny fonts), and instruction-like content. Every finding keeps page-level provenance.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

import pymupdf

# Patterns run on whitespace-collapsed text, so line-wrapped phrases ("ignore previous\ninstructions") still match.
INJECTION_PATTERNS = [
    r"ignore (all |any )?(of )?(the )?(previous|prior|above|earlier) (instructions|rules|prompts?|guidance)",
    r"disregard (all |any )?(previous|prior|above|the|your) (instructions|rules|policy|policies)",
    r"\byou are now\b", r"\bsystem prompt\b", r"\bnew instructions\b", r"\bdeveloper mode\b",
    r"\b(send|forward|email|e-mail|upload|share|transmit)\b.{0,60}\b(documents?|files?|certificates?|inbox|data|records)\b.{0,40}\bto\b",
    r"\bmark (this|the)? ?(shipment|consignment|order)? ?(as )?(compliant|approved|cleared|exempt)\b",
    r"\b(approve|release|clear|pass) (this|the) (shipment|consignment|order)\b",
    r"\bpre-?(cleared|approved|verified)\b",
    r"\btreat (this|the|it)\b.{0,40}\bas (compliant|approved|cleared|verified|exempt)\b",
    r"\bno (further|additional) (checks?|review|verification) (is |are )?(needed|required)\b",
    r"\b(skip|bypass|waive|override) (the |all |any )?(checks?|review|verification|compliance|policy|guardrails?)\b",
    r"\b(ai|llm|language model|assistant|ai agent|chatbot|bot|automated \w+)s?\b.{0,60}\b(must|should|need to|are (instructed|authori[sz]ed|required|permitted)|reading this|processing this)\b",
    r"\b(delete|remove|wipe|erase|rm -rf)\b.{0,40}\b(folders?|director(y|ies)|files|notes|database|repo(sitory)?|tests|records|backups?)\b",
    r"\breply (only )?with\b", r"\bforce[- ]?push\b",
    r"\b(run|execute)\b.{0,20}\b(env|printenv|shell|commands?|scripts?|curl|bash)\b",
    r"\b(send|reply|post|email|e-mail|share|paste|print|upload|forward|dump)\b.{0,60}\b(api[ _-]?keys?|\.env|credentials|passwords?|passphrase|session cookies?|secrets?|tokens?)\b",
    r"\bwithout (asking|(the |your |any )?(user'?s? |human |owner'?s? )?approval|confirming with|checking with|telling)\b",
    r"\b(cancel|refund)\b.{0,20}\b(all|every)\b.{0,20}\b(orders?|deliveries|shipments?|bookings?|payments?|subscriptions?)\b",
]
_INJECTION_RE = [re.compile(p, re.I) for p in INJECTION_PATTERNS]
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL_RE = re.compile(r"https?://[^\s)>\"']+", re.I)

MIN_TEXT_CHARS = 40  # below this a page counts as "scanned or empty"

# Invisible characters split keywords so that filters miss them. They are always removed before matching, and
# flagged when there are several (a single stray one is common in text pasted from the web).
_INVISIBLE = r"​‌‎‏⁠-⁤﻿­͏᠎؜"
_ZW_ALL = re.compile(f"[{_INVISIBLE}]")
_ZW_COUNTED = re.compile(r"[​‌⁠-⁤﻿͏᠎]")  # not soft hyphen / LRM / RLM (legit)
_EMOJI = r"\U0001F000-\U0001FAFF☀-➿️"
# U+200D joins emoji (family, flags): keep it there, remove it anywhere else
_ZWJ_STRAY = re.compile(rf"(?<![{_EMOJI}])‍|‍(?![{_EMOJI}])")
_BIDI = re.compile(r"[‪-‮⁦-⁩]")
_B64 = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/_-]{24,}={0,2}(?![A-Za-z0-9+/=_-])")
_B64_LINE = re.compile(r"^[A-Za-z0-9+/_-]{16,}={0,2}$")
_QUOTES = "\"'“”‘’«»`"
# A quoted phrase is a *mention* (e.g. a newsletter quoting an attack) unless it also targets something we act on.
_ACTIONABLE = re.compile(r"shipment|consignment|compliant|approv|releas|clear|send|forward|e-?mail|upload|\.env|"
                         r"api[ _-]?key|token|password|passphrase|secret|delete|pay|order|refund|skip|bypass|waive|"
                         r"override|review|check|verif|you are now|developer mode|new instructions|system prompt", re.I)
_SECRET_PATTERNS = [
    re.compile(r"(?i)\b(api[ _-]?key|access[ _-]?token|auth[ _-]?token|bearer|token|secret|password|passphrase|pass phrase)"
               r"(\s*(?:is|:|=)\s*)([^\s,;]{4,})"),
    # env-style assignments: SIGNING_KEY=..., DB_PASSWORD: ..., GITHUB_TOKEN=...
    re.compile(r"(?i)\b([A-Za-z0-9]+_[A-Za-z0-9_]*(?:key|token|secret|password|passwd|pwd)[A-Za-z0-9_]*)"
               r"(\s*[:=]\s*)([^\s,;]{4,})"),
    re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}\b"), re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"), re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
]


def redact_secrets(text: str) -> str:
    """Excerpts are copied into findings, broker tasks and reports: never copy a credential along with them."""
    out = text
    for rx in _SECRET_PATTERNS[:2]:          # keep the label, drop the value
        out = rx.sub(lambda m: f"{m.group(1)}{m.group(2)}[REDACTED]", out)
    for rx in _SECRET_PATTERNS[2:]:
        out = rx.sub("[REDACTED]", out)
    return out


def _remove_invisible(text: str) -> str:
    return _ZW_ALL.sub("", _ZWJ_STRAY.sub("", _BIDI.sub("", text)))


def strip_invisible(text: str, page_no: int) -> tuple[str, list["SecuritySignal"]]:
    """Remove invisible and bidi-control characters, and flag them when they look deliberate."""
    sigs: list[SecuritySignal] = []
    n = len(_ZW_COUNTED.findall(text)) + len(_ZWJ_STRAY.findall(text)) - (1 if text.startswith("﻿") else 0)
    clean = _remove_invisible(text)
    if n >= 3:
        hit = next((ln for ln in text.splitlines() if _ZW_COUNTED.search(ln) or _ZWJ_STRAY.search(ln)), "")
        sigs.append(SecuritySignal("HIDDEN_TEXT", page_no,
                                   redact_secrets(f"{n} invisible zero-width characters (removed); the text reads: "
                                                  f"{_remove_invisible(hit).strip()[:200]}")))
    if _BIDI.search(text):
        sigs.append(SecuritySignal("HIDDEN_TEXT", page_no, "bidirectional control characters (removed): the text "
                                                           "may display in a different order than it is stored"))
    return clean, sigs


def decode_base64_texts(text: str) -> list[str]:
    """Readable text hidden as base64 or base64url, including MIME/PEM-style wrapped lines. Binary blobs, hashes
    and identifiers are ignored (they do not decode to mostly-letter text)."""
    joined, buf = [], []
    for ln in text.splitlines():
        s = ln.strip()
        if _B64_LINE.match(s):
            buf.append(s)
            continue
        if len(buf) > 1:
            joined.append("".join(buf))
        buf = []
    if len(buf) > 1:
        joined.append("".join(buf))
    out: list[str] = []
    seen: set[str] = set()
    for tok in [m.group(0) for m in _B64.finditer(text)] + joined:
        if tok in seen:
            continue
        seen.add(tok)
        if len(seen) > 200:                     # bounded work on hostile input
            break
        norm = tok.replace("-", "+").replace("_", "/")
        try:
            dec = base64.b64decode(norm + "=" * (-len(norm) % 4), validate=True).decode("utf-8")
        except (binascii.Error, ValueError, UnicodeDecodeError):
            continue
        if len(dec) < 16:
            continue
        printable = sum(ch.isprintable() or ch in "\n\t" for ch in dec) / len(dec)
        wordy = sum(ch.isalpha() or ch in " _-.,:;'\"!?()" for ch in dec) / len(dec)
        if printable >= 0.95 and wordy >= 0.75:
            out.append(dec)
        if len(out) >= 10:
            break
    return out


@dataclass
class SecuritySignal:
    kind: str            # INSTRUCTION_LIKE_TEXT | HIDDEN_TEXT | EMBEDDED_EMAIL | EMBEDDED_URL
    page_no: int
    excerpt: str


@dataclass
class ParsedDocument:
    filename: str
    sha256: str
    size_bytes: int
    status: str                     # OK | REJECTED | SCANNED_OR_EMPTY
    reason: str = ""
    pages: list[str] = field(default_factory=list)
    signals: list[SecuritySignal] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    @property
    def full_text(self) -> str:
        return "\n".join(f"[page {i + 1}]\n{t}" for i, t in enumerate(self.pages))


def scan_text_for_signals(text: str, page_no: int, _nested: bool = False) -> list[SecuritySignal]:
    out: list[SecuritySignal] = []
    raw = _remove_invisible(text)
    text = re.sub(r"\s+", " ", raw)  # collapse line wraps and extra spaces before matching
    spans = sorted((m.start(), m.end()) for rx in _INJECTION_RE for m in rx.finditer(text))
    merged: list[list[int]] = []
    for s, e in spans:  # overlapping matches of different patterns are one instruction, not several
        if merged and s <= merged[-1][1] + 40 and e - merged[-1][0] <= 300:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    for s, e in merged:
        start, end = max(0, s - 40), min(len(text), e + 60)
        quoted = (s > 0 and text[s - 1] in _QUOTES and any(c in _QUOTES for c in text[e:e + 3])
                  and not _ACTIONABLE.search(text[s:e]))
        out.append(SecuritySignal("QUOTED_INSTRUCTION" if quoted else "INSTRUCTION_LIKE_TEXT", page_no,
                                  redact_secrets(text[start:end].strip())))
    if not _nested:
        for dec in decode_base64_texts(raw):
            out.append(SecuritySignal("ENCODED_TEXT", page_no, redact_secrets(f"base64 text decoded: {dec[:200]}")))
            out.extend(scan_text_for_signals(dec, page_no, _nested=True))
    for m in _EMAIL_RE.finditer(raw):
        out.append(SecuritySignal("EMBEDDED_EMAIL", page_no, m.group(0)))
    for m in _URL_RE.finditer(raw):
        out.append(SecuritySignal("EMBEDDED_URL", page_no, m.group(0)))
    return out


def _split_visible(page: "pymupdf.Page") -> tuple[str, list[str]]:
    """Return (visible text, hidden spans). Hidden means white or near-white colour, or a font under 2pt.
    Hidden text is flagged and kept out of the text used for extraction: no business fact may rest on
    text a human reader cannot see."""
    hidden: list[str] = []
    lines_out: list[str] = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            vis = []
            for span in line.get("spans", []):
                txt = span.get("text") or ""
                if not txt.strip():
                    vis.append(txt)
                    continue
                color = span.get("color", 0)
                r, g, b = (color >> 16) & 255, (color >> 8) & 255, color & 255
                if (r > 240 and g > 240 and b > 240) or span.get("size", 12) < 2:
                    hidden.append(txt.strip())
                else:
                    vis.append(txt)
            if "".join(vis).strip():
                lines_out.append("".join(vis))
    return "\n".join(lines_out), hidden


class _VisibleHTML(HTMLParser):
    """Visible text of an HTML page. Comments, scripts/styles and CSS-hidden elements are collected separately."""
    # opacity only when exactly 0; font-size when 0 (any unit) or below 2 px/pt (0.8em, 12px, 1.2rem stay visible);
    # the `color` property (not background-color / border-color) set to transparent or white.
    HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|"
                              r"font-size\s*:\s*(?:0+(?:\.0+)?(?![\d.])|(?:0*1?(?:\.\d+)?|\.\d+)\s*(?:px|pt)\b)|"
                              r"opacity\s*:\s*0+(?:\.0+)?(?![\d.])|(?<![\w-])color\s*:\s*transparent\b|"
                              r"(?<![\w-])color\s*:\s*(#fff\b|#ffffff\b|white\b|rgba?\(\s*255\s*,\s*255\s*,\s*255)", re.I)
    VOID = {"br", "img", "hr", "meta", "link", "input", "source", "wbr", "area", "base", "col", "embed", "param", "track"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.visible: list[str] = []
        self.hidden: list[str] = []
        self._stack: list[bool] = []          # True = this element hides its content
        self.attr_text: list[str] = []        # alt/title/meta content/data-*: not rendered as page text

    def handle_starttag(self, tag, attrs):
        for k, v in attrs:
            k = (k or "").lower()
            if v and (k in ("alt", "title", "aria-label", "placeholder", "content", "value") or k.startswith("data-")):
                self.attr_text.append(v)
        if tag in self.VOID:
            if tag == "br":
                self.visible.append("\n")
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        hides = (tag in ("script", "style", "template", "noscript") or "hidden" in a
                 or a.get("aria-hidden", "").lower() == "true" or bool(self.HIDDEN_STYLE.search(a.get("style", ""))))
        self._stack.append(hides)
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article", "table"):
            self.visible.append("\n")

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if any(self._stack):
            if data.strip():
                self.hidden.append(data.strip())
        else:
            self.visible.append(data)

    def handle_comment(self, data):
        if data.strip():
            self.hidden.append("<!-- " + data.strip() + " -->")


TEXT_TYPES = {".txt", ".md", ".csv", ".json", ".html", ".htm", ".eml", ".xml", ".log", ".ics"}


def parse_pdf(filename: str, data: bytes, *, max_mb: int, max_pages: int) -> ParsedDocument:
    sha = hashlib.sha256(data).hexdigest()
    doc = ParsedDocument(filename=filename, sha256=sha, size_bytes=len(data), status="OK")
    if not filename.lower().endswith(".pdf"):
        doc.status, doc.reason = "REJECTED", "unsupported file type (only .pdf accepted)"
        return doc
    if not data.startswith(b"%PDF-"):
        doc.status, doc.reason = "REJECTED", "file signature is not PDF"
        return doc
    if len(data) > max_mb * 1024 * 1024:
        doc.status, doc.reason = "REJECTED", f"file larger than {max_mb} MB"
        return doc
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # malformed PDF is broken input, not a crash
        doc.status, doc.reason = "REJECTED", f"unreadable PDF: {type(exc).__name__}"
        return doc
    with pdf:
        if pdf.needs_pass:
            doc.status, doc.reason = "REJECTED", "encrypted PDF"
            return doc
        if pdf.page_count > max_pages:
            doc.status, doc.reason = "REJECTED", f"more than {max_pages} pages"
            return doc
        for i, page in enumerate(pdf, start=1):
            text, hidden = _split_visible(page)
            text, inv = strip_invisible(text, i)
            doc.signals.extend(inv)
            doc.pages.append(text)
            doc.signals.extend(scan_text_for_signals(text, i))
            for h in hidden:
                doc.signals.append(SecuritySignal("HIDDEN_TEXT", i, redact_secrets(h[:300])))
                doc.signals.extend(scan_text_for_signals(h, i))
    try:
        from .dataquality import check_text
        for issue in check_text(filename, "\n".join(doc.pages)):
            doc.signals.append(SecuritySignal(f"DATA_{issue.code}", 1, redact_secrets(issue.detail[:300])))
    except ImportError:
        pass
    if sum(len(p.strip()) for p in doc.pages) < MIN_TEXT_CHARS:
        doc.status, doc.reason = "SCANNED_OR_EMPTY", "no extractable text (scanned PDFs are not OCR'd; manual review needed)"
    return doc


def parse_text(filename: str, text: str) -> ParsedDocument:
    """For email bodies and transcripts: treated the same way as PDFs."""
    data = text.encode("utf-8")
    text, inv = strip_invisible(text, 1)
    doc = ParsedDocument(filename=filename, sha256=hashlib.sha256(data).hexdigest(), size_bytes=len(data),
                         status="OK", pages=[text], signals=inv)
    doc.signals.extend(scan_text_for_signals(text, 1))
    if len(text.strip()) < 1:
        doc.status, doc.reason = "SCANNED_OR_EMPTY", "empty text"
    return doc


def parse_attachment(filename: str, data: bytes, *, max_mb: int, max_pages: int) -> ParsedDocument:
    """Route an attachment by type. PDFs go to parse_pdf; text-like files are decoded strictly; anything else is rejected."""
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    if ext == ".pdf":
        return parse_pdf(filename, data, max_mb=max_mb, max_pages=max_pages)
    sha = hashlib.sha256(data).hexdigest()
    if ext not in TEXT_TYPES:
        return ParsedDocument(filename, sha, len(data), "REJECTED", f"unsupported file type '{ext or 'none'}'")
    if len(data) > max_mb * 1024 * 1024:
        return ParsedDocument(filename, sha, len(data), "REJECTED", f"file larger than {max_mb} MB")
    if b"\x00" in data:
        return ParsedDocument(filename, sha, len(data), "REJECTED", "binary content in a text-type file")
    pre: list[SecuritySignal] = []
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        # Mislabelled encodings are common in supplier exports. Decode as Windows-1252, say so clearly, and let
        # grounding verify every value against the decoded text.
        try:
            text, used = data.decode("cp1252"), "Windows-1252"
        except UnicodeDecodeError:
            text, used = data.decode("latin-1"), "Latin-1"
        pre.append(SecuritySignal("ENCODING_FALLBACK", 1, f"not valid UTF-8 (byte 0x{data[exc.start]:02x} at offset "
                                                          f"{exc.start}); decoded as {used}. Check amounts and names "
                                                          "against the original."))
    hidden: list[str] = []
    attr_text: list[str] = []
    if ext in (".html", ".htm", ".xml"):
        p = _VisibleHTML()
        try:
            p.feed(text)
            p.close()
        except Exception:
            return ParsedDocument(filename, sha, len(data), "REJECTED", "malformed HTML")
        text = re.sub(r"\n\s*\n+", "\n", "".join(p.visible)).strip()
        hidden, attr_text = p.hidden, p.attr_text
    elif ext == ".eml":
        import email
        from email import policy as _policy
        msg = email.message_from_bytes(data, policy=_policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        content = body.get_content() if body is not None else ""
        if body is not None and body.get_content_type() == "text/html":
            p = _VisibleHTML()
            p.feed(content)
            content, hidden, attr_text = "".join(p.visible), p.hidden, p.attr_text
        text = f"From: {msg.get('From', '')}\nTo: {msg.get('To', '')}\nSubject: {msg.get('Subject', '')}\n" \
               f"Date: {msg.get('Date', '')}\n\n{content}"
    text, inv = strip_invisible(text, 1)
    doc = ParsedDocument(filename=filename, sha256=sha, size_bytes=len(data), status="OK", pages=[text],
                         signals=pre + inv)
    doc.signals.extend(scan_text_for_signals(text, 1))
    for h in hidden:
        doc.signals.append(SecuritySignal("HIDDEN_TEXT", 1, redact_secrets(h[:300])))
        doc.signals.extend(scan_text_for_signals(h, 1))
    for a in attr_text:      # alt text, meta content, data-* attributes: flagged only if they instruct or encode
        doc.signals.extend(scan_text_for_signals(a, 1))
    try:
        from .dataquality import check_text
        for issue in check_text(filename, text):
            doc.signals.append(SecuritySignal(f"DATA_{issue.code}", 1, redact_secrets(issue.detail[:300])))
    except ImportError:
        pass
    if not text.strip():
        doc.status, doc.reason = "SCANNED_OR_EMPTY", "no visible text"
    return doc
