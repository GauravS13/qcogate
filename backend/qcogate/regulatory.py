"""Versioned QCO registry built from curated JSON files.

Each record carries its sources (URL, retrieval time, sha256) and a `primary_verified` flag. Records
not checked against the Gazette text cannot support a COMPLIANT or NON_COMPLIANT outcome on their
own: the decision engine fails closed to NEEDS_REVIEW.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .grounding import norm, parse_date, standard_no


@dataclass
class QCOProduct:
    product_key: str
    description: str
    indian_standard: str
    required_terms: list[str]
    any_terms: list[str]
    implementation: dict[str, str]          # enterprise category -> ISO date
    hs_hints: list[str] = field(default_factory=list)

    def implementation_date(self, category: str) -> date | None:
        return parse_date(self.implementation.get(category.upper()) or self.implementation.get("DEFAULT"))


@dataclass
class QCORecord:
    qco_id: str
    title: str
    so_number: str
    gazette_date: str
    issuing_authority: str
    primary_verified: bool
    products: list[QCOProduct]
    supersedes: list[str] = field(default_factory=list)
    exemptions: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    notes: str = ""
    path: str = ""

    @property
    def gazette(self) -> date | None:
        return parse_date(self.gazette_date)


@dataclass
class ProductMatch:
    record: QCORecord
    product: QCOProduct
    basis: str          # INDIAN_STANDARD | KEYWORDS
    confidence: str     # HIGH | MEDIUM


def load_registry(reg_dir: Path) -> list[QCORecord]:
    records: list[QCORecord] = []
    for f in sorted((reg_dir / "qcos").glob("*.json")):
        raw = json.loads(f.read_text(encoding="utf-8"))
        products = [QCOProduct(**p) for p in raw.pop("products", [])]
        records.append(QCORecord(products=products, path=str(f.name), **raw))
    return records


def in_force(records: list[QCORecord], as_of: date) -> tuple[list[QCORecord], list[str]]:
    """Records published on or before `as_of` that a later published record has not superseded.
    Also returns notes about any supersession it applied."""
    published = [r for r in records if r.gazette and r.gazette <= as_of]
    superseded = {sid for r in published for sid in r.supersedes}
    notes = [f"{sid} superseded by {r.qco_id} ({r.so_number})" for r in published for sid in r.supersedes]
    return [r for r in published if r.qco_id not in superseded], notes


def _std_no(s: str | None) -> str:
    """The standard's number, with or without the 'IS' prefix: 'IS 1660:2024', 'IS1660', '1660:2024' -> '1660'."""
    return standard_no(s) or ""


def _word(term: str, text: str) -> bool:
    return re.search(rf"\b{re.escape(term)}(s|es)?\b", text) is not None


def match_line_item(records: list[QCORecord], description: str | None, standard: str | None) -> list[ProductMatch]:
    out: list[ProductMatch] = []
    desc = norm(description or "")
    std = _std_no(standard)
    for r in records:
        for p in r.products:
            if std and _std_no(p.indian_standard) == std:
                out.append(ProductMatch(r, p, "INDIAN_STANDARD", "HIGH"))
                continue
            if desc and all(any(t in desc for t in alt.split("|")) for alt in p.required_terms) \
                    and any(t in desc for t in p.any_terms):
                out.append(ProductMatch(r, p, "KEYWORDS", "MEDIUM"))
    return out
