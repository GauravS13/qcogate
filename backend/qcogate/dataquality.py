"""Deterministic data-quality checks over already-decoded document text.

Broken data is reported (never silently trusted). Checks are conservative:
only clear, unambiguous problems are flagged. Stdlib only.
"""

from __future__ import annotations

import calendar
import csv
import itertools
import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation

MAX_ISSUES = 12
MAX_DETAIL = 240
TOL = Decimal("0.01")


@dataclass(frozen=True)
class DataIssue:
    code: str
    detail: str


def _cap(s: str) -> str:
    s = " ".join(s.split())
    return s if len(s) <= MAX_DETAIL else s[: MAX_DETAIL - 3] + "..."


def _issue(code: str, detail: str) -> DataIssue:
    return DataIssue(code, _cap(detail))


def _valid(y: int, m: int, d: int) -> bool:
    if not (1 <= y <= 9999 and 1 <= m <= 12):
        return False
    return 1 <= d <= calendar.monthrange(y, m)[1]


def _rows(nums: list[int], limit: int = 8) -> str:
    s = ", ".join(str(n) for n in nums[:limit])
    return s + (f" (+{len(nums) - limit} more)" if len(nums) > limit else "")


# --------------------------------------------------------------------------
# Check 1: invalid dates
# --------------------------------------------------------------------------

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_ISO = re.compile(r"(?<![\d\-/.])(\d{4})([-/])(\d{1,2})\2(\d{1,2})(?!\d)")
_DMY_W = re.compile(
    rf"(?<![\w/.\-])(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MON})\b\.?,?\s+(\d{{4}})(?!\d)",
    re.I,
)
_MDY_W = re.compile(
    rf"(?<![\w])({_MON})\b\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})(?!\d)",
    re.I,
)
_NUM = re.compile(r"(?<![\d\-/.])(\d{1,2})([/.\-])(\d{1,2})\2(\d{4})(?!\d|[./\-]\d)")
_ICS_DT = re.compile(
    r"^(DTSTART|DTEND|DTSTAMP)(?:;[^:\r\n]*)?:[ \t]*(\d{8})(?:T(\d{6})Z?)?[ \t]*$",
    re.I | re.M,
)
_OYEAR = r"(?<![A-Za-z0-9])[12][0-9Oo]{3}(?![A-Za-z0-9])"
_OYEAR_RE = re.compile(_OYEAR)
_OYEAR_LABEL = re.compile(
    r"\b(?:date|dated|year|issued|due|expiry|expires)\b[^\n]{0,40}?(" + _OYEAR[len("(?<![A-Za-z0-9])"):] + ")",
    re.I,
)


def _oyear_ok(tok: str) -> bool:
    letters = sum(c in "Oo" for c in tok)
    return letters >= 1 and (len(tok) - letters) >= 2


def _oyear_issue(tok: str) -> DataIssue:
    return _issue("INVALID_DATE", f"year '{tok}' contains a letter O, not a zero")


def _check_dates(text: str) -> list[DataIssue]:
    out: list[DataIssue] = []
    for m in _ISO.finditer(text):
        y, mo, d = int(m[1]), int(m[3]), int(m[4])
        if 1900 <= y <= 2199 and not _valid(y, mo, d):
            out.append(_issue("INVALID_DATE", f"impossible calendar date '{m[0]}' (month or day out of range)"))
    for m in _DMY_W.finditer(text):
        d, mo, y = int(m[1]), _MONTHS[m[2].lower()], int(m[3])
        if not _valid(y, mo, d):
            out.append(_issue("INVALID_DATE", f"impossible calendar date '{m[0]}' (day does not exist in that month)"))
    for m in _MDY_W.finditer(text):
        mo, d, y = _MONTHS[m[1].lower()], int(m[2]), int(m[3])
        if not _valid(y, mo, d):
            out.append(_issue("INVALID_DATE", f"impossible calendar date '{m[0]}' (day does not exist in that month)"))
    for m in _NUM.finditer(text):
        a, b, y = int(m[1]), int(m[3]), int(m[4])
        if 1900 <= y <= 2199 and not _valid(y, b, a) and not _valid(y, a, b):
            out.append(_issue("INVALID_DATE", f"impossible calendar date '{m[0]}' (invalid as both DD/MM and MM/DD)"))
    for m in _ICS_DT.finditer(text):
        v = m[2]
        if not _valid(int(v[:4]), int(v[4:6]), int(v[6:8])):
            out.append(_issue("INVALID_DATE", f"iCalendar {m[1].upper()} value '{v}' is not a real calendar date"))
    for m in _OYEAR_LABEL.finditer(text):
        if _oyear_ok(m[1]):
            out.append(_oyear_issue(m[1]))
    return out


# --------------------------------------------------------------------------
# Check 2: iCalendar ranges
# --------------------------------------------------------------------------

_VEVENT = re.compile(r"BEGIN:VEVENT(.*?)END:VEVENT", re.S | re.I)
_ICS_VAL = re.compile(r"^(DTSTART|DTEND)(?:;[^:\r\n]*)?:[ \t]*(\d{8})(?:T(\d{6})Z?)?[ \t]*$", re.I | re.M)


def _parse_ics(date: str, time: str | None) -> datetime | None:
    try:
        t = time or "000000"
        return datetime(int(date[:4]), int(date[4:6]), int(date[6:8]), int(t[:2]), int(t[2:4]), int(t[4:6]))
    except ValueError:
        return None


def _check_ics_ranges(text: str) -> list[DataIssue]:
    out: list[DataIssue] = []
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    for ev in _VEVENT.finditer(unfolded):
        vals: dict[str, tuple[str, datetime | None]] = {}
        for m in _ICS_VAL.finditer(ev[1]):
            raw = m[2] + (("T" + m[3]) if m[3] else "")
            vals.setdefault(m[1].upper(), (raw, _parse_ics(m[2], m[3])))
        if "DTSTART" in vals and "DTEND" in vals:
            (sr, s), (er, e) = vals["DTSTART"], vals["DTEND"]
            # same-format raw values still order correctly when the date itself is impossible (30 February)
            earlier = (e < s) if (s is not None and e is not None) else (len(sr) == len(er) and er < sr)
            if earlier:
                out.append(_issue("INVALID_DATE_RANGE", f"event DTEND '{er}' is earlier than DTSTART '{sr}'"))
    return out


# --------------------------------------------------------------------------
# Amount parsing
# --------------------------------------------------------------------------

_CUR = re.compile(r"(?i)(?:rs\.?|inr|usd|gbp|eur|[£$€₹])")
_AMT_OK = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?$")


def _parse_amount(s: str) -> Decimal | None:
    s = s.strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = _CUR.sub("", s).replace(" ", "").replace(" ", "")
    if s.startswith("-") or s.startswith("+"):
        pass
    if not _AMT_OK.match(s):
        return None
    try:
        v = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None
    return -v if neg else v


# --------------------------------------------------------------------------
# Check 3: CSV
# --------------------------------------------------------------------------

_TOTAL_CELL = re.compile(r"^\s*(closing |grand )?total\b", re.I)
_DELIMS = {",": "comma", ";": "semicolon", "\t": "tab"}


def _is_id_col(name: str) -> bool:
    n = name.strip().lower()
    return n == "id" or n.endswith("_id") or n.endswith(" id") or n in ("transaction id", "txn id", "reference")


def _check_csv(text: str) -> list[DataIssue]:
    out: list[DataIssue] = []
    text = text.lstrip("﻿")
    lines = [(i, ln) for i, ln in enumerate(text.splitlines(), 1) if ln.strip()]
    if len(lines) < 1:
        return out
    hno, hline = lines[0]
    delim = ","
    best = hline.count(",")
    for d in (";", "\t"):
        if hline.count(d) > best:
            delim, best = d, hline.count(d)
    header = next(csv.reader([hline], delimiter=delim))
    n = len(header)
    others = [d for d in _DELIMS if d != delim]

    bad_count: list[int] = []
    bad_delim: list[int] = []
    bad_quote: list[int] = []
    good: list[tuple[int, list[str]]] = []
    for no, ln in lines[1:]:
        if ln.count('"') % 2 == 1:
            bad_quote.append(no)
            continue
        try:
            row = next(csv.reader([ln], delimiter=delim, strict=True))
        except (csv.Error, StopIteration):
            bad_quote.append(no)
            continue
        if len(row) == n:
            good.append((no, row))
            continue
        alt = False
        for od in others:
            if od in ln:
                try:
                    k = len(next(csv.reader([ln], delimiter=od)))
                except (csv.Error, StopIteration):
                    continue
                if k == n or len(row) == 1:
                    alt = True
        (bad_delim if alt else bad_count).append(no)
    if bad_count:
        out.append(_issue("MALFORMED_CSV", f"rows {_rows(bad_count)} do not have the header's {n} fields (wrong field count)"))
    if bad_delim:
        out.append(_issue("MALFORMED_CSV", f"rows {_rows(bad_delim)} use a different delimiter than the header ({_DELIMS[delim]})"))
    if bad_quote:
        out.append(_issue("MALFORMED_CSV", f"rows {_rows(bad_quote)} have unbalanced quotes"))

    # duplicate ids
    for ci, name in enumerate(header):
        if not _is_id_col(name):
            continue
        seen: dict[str, list[int]] = {}
        blank: list[int] = []
        for no, row in good:
            if any(_TOTAL_CELL.match(c) for c in row):
                continue
            v = row[ci].strip()
            if v:
                seen.setdefault(v, []).append(no)
            else:
                blank.append(no)
        filled = sum(len(r) for r in seen.values())
        if blank and filled and filled / (filled + len(blank)) >= 0.8:
            out.append(_issue("MALFORMED_CSV", f"rows {_rows(blank)} have an empty '{name.strip()}' (required field)"))
        dups = [(v, r) for v, r in seen.items() if len(r) > 1]
        # Only a mostly-unique column is a key: a sensor or customer id repeating in a log is normal.
        strict_key = name.strip().lower() in ("id", "transaction id", "transaction_id", "txn id", "txn_id",
                                               "reference", "invoice no", "invoice_no", "invoice number")
        if dups and filled and (strict_key or len(seen) / filled >= 0.8):
            parts = "; ".join(f"'{v}' at rows {_rows(r, 5)}" for v, r in dups[:3])
            out.append(_issue("DUPLICATE_ID", f"duplicate values in column '{name.strip()}': {parts}"))

    # totals
    low = [h.strip().lower() for h in header]
    amt = next((i for i, h in enumerate(low) if "amount" in h), None)
    if amt is None:
        amt = next((i for i, h in enumerate(low) if "value" in h), None)
    if amt is None:
        amt = next((i for i, h in enumerate(low) if "total" in h), None)
    if amt is not None:
        trows = [(no, r) for no, r in good if any(_TOTAL_CELL.match(c) for c in r)]
        if len(trows) == 1:
            stated = _parse_amount(trows[0][1][amt])
            if stated is not None:
                total = Decimal(0)
                ok = bad = 0
                for no, r in good:
                    if no == trows[0][0]:
                        continue
                    cell = r[amt].strip()
                    if not cell:
                        continue
                    v = _parse_amount(cell)
                    if v is None:
                        bad += 1
                    else:
                        total += v
                        ok += 1
                if ok and abs(total - stated) > TOL:
                    out.append(_issue(
                        "TOTAL_MISMATCH",
                        f"stated total {stated:.2f} does not equal the sum of rows {total:.2f} "
                        f"({ok} rows summed, {bad} rows unparseable)",
                    ))
    return out


# --------------------------------------------------------------------------
# Check 4: JSON
# --------------------------------------------------------------------------


def _unclosed(text: str) -> bool:
    depth = 0
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return in_str or depth > 0


def _recover_array(text: str) -> list:
    s = text.lstrip()
    if not s.startswith("["):
        return []
    dec = json.JSONDecoder()
    i = 1
    items: list = []
    n = len(s)
    while True:
        while i < n and s[i] in " \t\r\n":
            i += 1
        if i >= n or s[i] == "]":
            break
        try:
            obj, i = dec.raw_decode(s, i)
        except ValueError:
            break
        items.append(obj)
        while i < n and s[i] in " \t\r\n":
            i += 1
        if i < n and s[i] == ",":
            i += 1
        else:
            break
    return items


def _walk_json(obj, out: list[DataIssue], depth: int = 0) -> None:
    if depth > 50:
        return
    if isinstance(obj, list):
        seen: dict = {}
        for el in obj:
            if isinstance(el, dict) and "id" in el and isinstance(el["id"], (str, int)) and not isinstance(el["id"], bool):
                seen[el["id"]] = seen.get(el["id"], 0) + 1
        for k, c in seen.items():
            if c > 1:
                out.append(_issue("DUPLICATE_ID", f"duplicate id '{k}' appears {c} times in the same list"))
        for el in obj:
            _walk_json(el, out, depth + 1)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, str) and isinstance(k, str) and ("year" in k.lower() or "date" in k.lower()):
                for m in _OYEAR_RE.finditer(v):
                    if _oyear_ok(m[0]):
                        out.append(_oyear_issue(m[0]))
            _walk_json(v, out, depth + 1)


def _check_json(text: str) -> list[DataIssue]:
    out: list[DataIssue] = []
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as e:
        stripped_tail = len(re.sub(r"\s", "", text[e.pos:]))
        trunc = stripped_tail <= 5 or _unclosed(text)
        detail = f"JSON parse error at line {e.lineno} column {e.colno}: {e.msg}"
        if trunc:
            detail += "; file appears truncated"
        items = _recover_array(text)
        if items:
            detail += f"; {len(items)} complete records recoverable"
        out.append(_issue("MALFORMED_JSON", detail))
        if items:
            _walk_json(items, out)
        return out
    except RecursionError:
        return [_issue("MALFORMED_JSON", "JSON is nested too deeply to parse")]
    _walk_json(obj, out)
    return out


# --------------------------------------------------------------------------
# Check 5: plain-text totals
# --------------------------------------------------------------------------

_LEAD = r"^[\s|*#>\-_]*"
_SUB_RE = re.compile(_LEAD + r"(sub-?\s?total|net\s+amount)\b", re.I)
_TAX_RE = re.compile(_LEAD + r"(vat|gst|igst|cgst|sgst|sales\s+tax|tax)\b", re.I)
_TOT_RE = re.compile(_LEAD + r"(grand\s+total|invoice\s+total|total\s+due|amount\s+due|total\s+amount|total)\b", re.I)
_SKIP_WORDS = re.compile(
    r"\b(shipping|delivery|freight|discount|postage|handling|surcharge|adjustment|rounding|"
    r"deposit|credit|paid|balance|fees?|tip|levy|duty|duties|deduction|withholding|tds|cess)\b",
    re.I,
)
_PCT = re.compile(r"\d+(?:\.\d+)?\s*%")
_INCL = re.compile(r"\(\s*(?:incl(?:uding|\.)?|inc\.?)\s*(?:vat|tax|gst)?\s*\)", re.I)
_NUMTOK = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?")
_REST_OK = re.compile(r"^[\s:=\-–.()@,\d]*$")
_ARITH = re.compile(
    r"(?<![\w.])(\d[\d,]*(?:\.\d+)?)(?:\s+x\s+|\s*[×@]\s*)(?:(?:rs\.?|inr|usd|gbp|eur|[£$€₹])\s*)?"
    r"(\d[\d,]*(?:\.\d+)?)\s*=\s*(?:(?:rs\.?|inr|usd|gbp|eur|[£$€₹])\s*)?(\d[\d,]*(?:\.\d+)?)(?![\d])",
    re.I,
)


_RATE_WORDS = re.compile(r"\b(at|on|of|rate|@)\b", re.I)   # "VAT at 0% ....", "GST @ 18% on"


def _line_amount(rest: str) -> Decimal | None:
    rest = _PCT.sub(" ", rest)
    rest = _RATE_WORDS.sub(" ", rest)
    rest = _INCL.sub(" ", rest)
    rest = _CUR.sub(" ", rest)
    if not _REST_OK.match(rest):
        return None
    toks = _NUMTOK.findall(rest)
    if not toks:
        return None
    return _parse_amount(toks[-1])


def _check_text_totals(text: str) -> list[DataIssue]:
    out: list[DataIssue] = []
    subs: list[Decimal] = []
    taxes: list[tuple[str, Decimal]] = []
    tots: list[Decimal] = []
    blocked = False
    for ln in text.splitlines():
        if len(ln) > 300:
            continue
        for m in _ARITH.finditer(ln):
            try:
                q, u, a = (Decimal(g.replace(",", "")) for g in m.groups())
            except InvalidOperation:
                continue
            if abs(q * u - a) > TOL:
                out.append(_issue("TOTAL_MISMATCH", f"line '{m[0]}': {q} x {u} is {q * u:.2f}, not {a}"))
        if not any(c.isdigit() for c in ln):
            continue
        if _SKIP_WORDS.search(ln):
            blocked = True
            continue
        for rx, kind in ((_SUB_RE, "s"), (_TAX_RE, "t"), (_TOT_RE, "T")):
            m = rx.match(ln)
            if not m:
                continue
            v = _line_amount(ln[m.end():])
            if v is not None:
                if kind == "s":
                    subs.append(v)
                elif kind == "t":
                    taxes.append((" ".join(m[1].split()), v))
                else:
                    tots.append(v)
            break
    if not blocked and len(set(subs)) == 1 and taxes and len(set(tots)) == 1:
        sub, tot = subs[0], tots[0]
        if len(taxes) <= 10:
            matched = False
            for r in range(1, len(taxes) + 1):
                for combo in itertools.combinations(taxes, r):
                    if abs(sub + sum(v for _, v in combo) - tot) <= TOL:
                        matched = True
                        break
                if matched:
                    break
            if not matched:
                parts = " + ".join(f"{n} {v:.2f}" for n, v in taxes)
                calc = sub + sum(v for _, v in taxes)
                out.append(_issue("TOTAL_MISMATCH", f"Subtotal {sub:.2f} + {parts} = {calc:.2f}, but the stated total is {tot:.2f}"))
    return out


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def check_text(filename: str, text: str) -> list[DataIssue]:
    """Run every check relevant to the file type. Never raises; <=12 de-duplicated issues."""
    try:
        name = str(filename or "").lower()
        ext = name.rsplit(".", 1)[-1] if "." in name else ""
        text = text if isinstance(text, str) else str(text or "")
        text = text.replace("\r\n", "\n").replace("\r", "\n")   # CRLF files (iCalendar, Windows exports)
    except Exception:
        return []
    checks = [_check_dates]
    if ext == "ics" or "BEGIN:VEVENT" in text:
        checks.append(_check_ics_ranges)
    if ext == "csv":
        checks.append(_check_csv)
    elif ext == "json":
        checks.append(_check_json)
    else:
        checks.append(_check_text_totals)
    result: list[DataIssue] = []
    seen: set[tuple[str, str]] = set()
    for chk in checks:
        try:
            found = chk(text)
        except Exception:
            continue
        for i in found:
            key = (i.code, i.detail)
            if key not in seen:
                seen.add(key)
                result.append(i)
    return result[:MAX_ISSUES]
