"""Convert the saved BIS FMCS licensee list (HTML, services.bis.gov.in/php/BIS_2.0/fmcs/All_fmcs_list.php) into a
dated registry snapshot. The HTML is untrusted: it is parsed as data only, and none of its scripts or links are used."""
from __future__ import annotations

import hashlib
import html
import json
import re
from datetime import datetime
from pathlib import Path

SOURCE_URL = "https://www.services.bis.gov.in/php/BIS_2.0/fmcs/All_fmcs_list.php"
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", fragment))).strip()


def _date(s: str) -> str | None:
    m = re.match(r"(\d{2})-([A-Z]{3})-(\d{2})", s.strip().upper())
    if not m:
        return None
    try:
        return datetime.strptime(f"{m.group(1)}-{m.group(2).title()}-20{m.group(3)}", "%d-%b-%Y").date().isoformat()
    except ValueError:
        return None


def _standard(s: str) -> str:
    m = re.search(r"IS\s*(\d+)\s*(?:\(\s*Part\s*\d+\s*\))?\s*:?\s*(\d{4})?", s, re.I)
    if not m:
        return s.strip()
    return f"IS {m.group(1)}" + (f":{m.group(2)}" if m.group(2) else "")


def parse_rows(raw_html: str) -> list[dict]:
    entries = []
    for row in _ROW.findall(raw_html):
        cells = _CELL.findall(row)
        if len(cells) < 7:
            continue                      # header or malformed row: skipped, not guessed
        parts = [_text(p) for p in re.split(r"<br\s*/?>", cells[2], flags=re.I)]
        holder = parts[0].rstrip(",").strip() if parts else ""
        fields = {}
        for p in parts[1:]:
            k, _, v = p.partition(":")
            fields[k.strip().lower()] = v.strip()
        country = fields.get("country", "")
        address = ", ".join(x for x in (fields.get("address", ""), fields.get("city", "").strip(" -"), country) if x)
        entries.append({
            "licence_number": _text(cells[1]),
            "holder_name": holder,
            "factory_address": address,
            "country": country,
            "indian_standard": _standard(_text(cells[4])),
            "products": [t for t in [_text(cells[6]).rstrip(": ").strip()] if t],
            "valid_from": None,
            "valid_until": _date(_text(cells[3])),
            "status": _text(cells[5]) or "UNKNOWN",
        })
    return entries


def import_fmcs(html_path: str, retrieved: str, out_dir: Path) -> Path:
    data = Path(html_path).read_bytes()
    entries = parse_rows(data.decode("utf-8", errors="replace"))
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"bis_fmcs_snapshot_{retrieved}.json"
    out.write_text(json.dumps({
        "source": {"source_type": "BIS_FMCS_SNAPSHOT", "url": SOURCE_URL, "retrieved_at": retrieved,
                   "sha256": hashlib.sha256(data).hexdigest(), "rows": len(entries),
                   "landing_page_last_updated": "2025-12-23",
                   "note": "Snapshot of the public BIS FMCS licensee list. 'Variety/Brand Names' is the list's short "
                           "description; full scope details are in BIS's per-licence popup and were not fetched. "
                           "A licence appearing here does not mean every product or factory of the holder is covered."},
        "entries": entries}, indent=1, ensure_ascii=False), encoding="utf-8")
    return out
