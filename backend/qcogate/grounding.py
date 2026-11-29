"""Deterministic grounding: a value from the LLM counts only if its quote really appears in the
document and the value matches that quote. This catches hallucinated or invented fields."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from .models import Quoted

_WS = re.compile(r"\s+")
_TRANSLATE = str.maketrans({"–": "-", "—": "-", "‘": "'", "’": "'", "“": '"', "”": '"',
                            " ": " "})

_QTY_RE = re.compile(r"\b(?:qty|quantity)\b\.?\s*:?\s*(\d[\d,]*(?:\.\d+)?)", re.I)
_QTY_SUFFIX_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:pcs|pieces|units|nos|sets)\b", re.I)

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def norm(s: str) -> str:
    return _WS.sub(" ", s.translate(_TRANSLATE)).strip().lower()


_STD_PREFIXED = re.compile(r"\bis\s*[-:.]?\s*(\d{3,5})(?!\d)")
_STD_BARE = re.compile(r"^\s*(\d{3,5})\s*(?:\([^)]*\))?\s*(?::\s*(?:19|20)\d{2})?\s*$")


def standard_no(s: str | None) -> str | None:
    """Indian Standard number: 'IS 1660:2024', 'IS-1660', '1660:2024' -> '1660'. A bare number is accepted only
    when the whole value is a standard number, so a year or a number in prose ('2026 edition') never matches.
    Part numbers ('IS 302 (Part 2)') are not compared."""
    t = norm(s or "")
    m = _STD_PREFIXED.search(t) or _STD_BARE.match(t)
    return m.group(1) if m else None


def norm_key(s: str) -> str:
    """Alphanumerics only, used for IDs, model numbers and licence numbers."""
    return re.sub(r"[^a-z0-9]", "", norm(s))


def parse_date(s: str | None) -> date | None:
    if not s:
        return None
    t = norm(s).replace(",", " ")
    t = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t)
    t = _WS.sub(" ", t).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    m = re.fullmatch(r"(\d{1,2}) ([a-z]+)\.? (\d{4})", t)
    if m and m.group(2)[:3] in _MONTHS:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(2)[:3]], int(m.group(1)))
        except ValueError:
            return None
    m = re.fullmatch(r"([a-z]+)\.? (\d{1,2}) (\d{4})", t)
    if m and m.group(1)[:3] in _MONTHS:
        try:
            return date(int(m.group(3)), _MONTHS[m.group(1)[:3]], int(m.group(2)))
        except ValueError:
            return None
    return None


@dataclass
class Grounded:
    field: str
    value: str | None
    status: str            # GROUNDED | ABSENT | UNGROUNDED | INCONSISTENT
    page_no: int | None = None
    quote: str | None = None
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "GROUNDED"


def locate(quote: str, pages: list[str]) -> int | None:
    q = norm(quote)
    if not q:
        return None
    for i, page in enumerate(pages, start=1):
        if q in norm(page):
            return i
    return None


def ground(field: str, q: Quoted, pages: list[str], kind: str = "text") -> Grounded:
    if q is None or q.value in (None, ""):
        return Grounded(field, None, "ABSENT")
    if not q.quote:
        return Grounded(field, q.value, "UNGROUNDED", reason="no supporting quote returned")
    page = locate(q.quote, pages)
    if page is None:
        return Grounded(field, q.value, "UNGROUNDED", quote=q.quote, reason="quote not found in document text")
    if kind == "date":
        dv, dq = parse_date(q.value), parse_date(q.quote) or _date_inside(q.quote)
        if dv is None or dq is None or dv != dq:
            return Grounded(field, q.value, "INCONSISTENT", page, q.quote, "date value does not match quoted text")
        return Grounded(field, dv.isoformat(), "GROUNDED", page, q.quote)
    if kind == "number":
        v = _to_number(q.value)
        # If the quote labels a quantity ("Qty 1200", "1200 pcs"), the value must be that labelled number.
        labelled = [_to_number(m) for m in _QTY_RE.findall(q.quote)] + \
                   [_to_number(m) for m in _QTY_SUFFIX_RE.findall(q.quote)]
        candidates = labelled or [_to_number(m) for m in re.findall(r"\d[\d,]*(?:\.\d+)?", q.quote)]
        if v is None or v not in candidates:
            return Grounded(field, q.value, "INCONSISTENT", page, q.quote, "number not present in quoted text")
        return Grounded(field, str(int(v)) if v.is_integer() else str(v), "GROUNDED", page, q.quote)
    if len(norm_key(q.value)) < 1 or len(norm(q.quote)) < 2:
        return Grounded(field, q.value, "UNGROUNDED", page, q.quote, "value or quote too short to verify")
    if norm_key(q.value) not in norm_key(q.quote):
        return Grounded(field, q.value, "INCONSISTENT", page, q.quote, "value not contained in quoted text")
    return Grounded(field, q.value, "GROUNDED", page, q.quote)


def _to_number(s: str | None) -> float | None:
    if s is None:
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _date_inside(text: str) -> date | None:
    for m in re.finditer(r"\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{1,2}(?:st|nd|rd|th)? [A-Za-z]+\.? \d{4}|[A-Za-z]+\.? \d{1,2},? \d{4}",
                         text):
        d = parse_date(m.group(0))
        if d:
            return d
    return None
