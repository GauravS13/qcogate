"""Consolidate grounded extractions from several documents into one set of shipment facts.
Ungrounded or inconsistent values are dropped and reported, never used."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .grounding import Grounded, ground
from .models import DocType, DocumentExtraction


@dataclass
class Fact:
    value: str | None
    doc: str | None = None
    page: int | None = None
    quote: str | None = None

    @property
    def present(self) -> bool:
        return self.value not in (None, "")

    def evidence(self) -> dict:
        return {"source_type": "SHIPMENT_DOCUMENT", "source_ref": self.doc, "page_no": self.page, "excerpt": self.quote}


@dataclass
class LineFact:
    description: Fact
    model: Fact
    quantity: Fact
    hs_code: Fact
    indian_standard: Fact
    source_doc: str


@dataclass
class ShipmentFacts:
    fields: dict[str, Fact] = field(default_factory=dict)
    per_doc: dict[str, list[tuple[str, str, Fact]]] = field(default_factory=dict)  # field -> [(doc_type, file, fact)]
    line_items: list[LineFact] = field(default_factory=list)
    licence_products: list[Fact] = field(default_factory=list)
    doc_types: dict[str, str] = field(default_factory=dict)                       # filename -> doc type
    rejected: list[Grounded] = field(default_factory=list)                        # ungrounded/inconsistent
    instruction_like: list[tuple[str, str]] = field(default_factory=list)         # (file, text)
    line_counts: dict[str, int] = field(default_factory=dict)                     # filename -> number of line items
    derived: list[tuple[str, str]] = field(default_factory=list)                  # (field, note): read by code, not LLM

    def get(self, name: str) -> Fact:
        return self.fields.get(name) or Fact(None)


# field -> (kind, doc types in priority order)
FIELD_SOURCES: dict[str, tuple[str, list[DocType]]] = {
    "po_number": ("text", [DocType.PURCHASE_ORDER]),
    "po_date": ("date", [DocType.PURCHASE_ORDER]),
    "invoice_number": ("text", [DocType.COMMERCIAL_INVOICE]),
    "invoice_date": ("date", [DocType.COMMERCIAL_INVOICE]),
    "bl_number": ("text", [DocType.BILL_OF_LADING]),
    "bl_date": ("date", [DocType.BILL_OF_LADING]),
    "po_reference": ("text", [DocType.COMMERCIAL_INVOICE, DocType.BILL_OF_LADING, DocType.PRODUCT_SPEC]),
    "supplier_name": ("text", [DocType.COMMERCIAL_INVOICE, DocType.PURCHASE_ORDER]),
    "consignee_name": ("text", [DocType.BILL_OF_LADING, DocType.COMMERCIAL_INVOICE]),
    "manufacturer_name": ("text", [DocType.PRODUCT_SPEC, DocType.COMMERCIAL_INVOICE, DocType.PURCHASE_ORDER]),
    "manufacturing_address": ("text", [DocType.PRODUCT_SPEC, DocType.COMMERCIAL_INVOICE, DocType.PURCHASE_ORDER]),
    "licence_number": ("text", [DocType.BIS_CERTIFICATE, DocType.PRODUCT_SPEC, DocType.COMMERCIAL_INVOICE]),
    "licence_holder": ("text", [DocType.BIS_CERTIFICATE]),
    "licence_factory_address": ("text", [DocType.BIS_CERTIFICATE]),
    "licence_indian_standard": ("text", [DocType.BIS_CERTIFICATE]),
    "licence_valid_from": ("date", [DocType.BIS_CERTIFICATE]),
    "licence_valid_until": ("date", [DocType.BIS_CERTIFICATE]),
    "claimed_exemption": ("text", [DocType.EXEMPTION_DECLARATION, DocType.COMMERCIAL_INVOICE, DocType.EMAIL_BODY]),
}


def _raw_field(ex: DocumentExtraction, name: str, doc_type: DocType):
    if name in ("po_number", "invoice_number", "bl_number"):
        return ex.document_number
    if name in ("po_date", "invoice_date"):
        return ex.document_date
    if name == "bl_date":
        return ex.shipped_on_board_date if ex.shipped_on_board_date.value else ex.document_date
    return getattr(ex, name)


_IS_NUMBER = re.compile(r"\bIS[\s-]?(\d{3,5})\s*:\s*((?:19|20)\d{2})\b")
_TRADE = (DocType.COMMERCIAL_INVOICE, DocType.PURCHASE_ORDER, DocType.PRODUCT_SPEC)


def _standard_backstop(facts: ShipmentFacts, docs: list[tuple[str, list[str], DocumentExtraction]]) -> None:
    """An Indian Standard number is a fixed pattern ("IS 1660:2024"), so when the extractor missed it we read it
    deterministically: from a trade-document page that names the line's model and carries exactly ONE distinct
    IS number. The quote is the verbatim page text. Several different numbers on the page: ambiguous, left
    unset, so the rules stay cautious (PRODUCT_SCOPE_UNCERTAIN)."""
    def _rx(model: str) -> re.Pattern:
        return re.compile(rf"(?<![\w-]){re.escape(model)}(?![\w-])", re.I)

    models = {lf.model.value for lf in facts.line_items if lf.model.present}
    for lf in facts.line_items:
        if lf.indian_standard.present or not lf.model.present:
            continue
        model_rx = _rx(lf.model.value)
        others = [_rx(m) for m in models if m != lf.model.value]
        found: dict[str, Fact] = {}
        for filename, pages, ex in docs:
            if ex.doc_type not in _TRADE:
                continue
            for no, text in enumerate(pages, start=1):
                if not model_rx.search(text):
                    continue
                # 1) same line as the model (invoice/PO rows); 2) else the page, only if no other model is on it
                lines = [ln for ln in text.splitlines() if model_rx.search(ln)]
                nums = {f"IS {m.group(1)}:{m.group(2)}": m.group(0) for ln in lines for m in _IS_NUMBER.finditer(ln)}
                if not nums and not any(o.search(text) for o in others):
                    nums = {f"IS {m.group(1)}:{m.group(2)}": m.group(0) for m in _IS_NUMBER.finditer(text)}
                if len(nums) == 1:
                    (value, quote), = nums.items()
                    found.setdefault(value, Fact(value, filename, no, quote))
        if len(found) == 1:
            lf.indian_standard = next(iter(found.values()))
            facts.derived.append(("indian_standard", f"{lf.model.value}: {lf.indian_standard.value} read from "
                                                    f"{lf.indian_standard.doc} p.{lf.indian_standard.page} "
                                                    "(deterministic, extractor left it empty)"))


def build_facts(docs: list[tuple[str, list[str], DocumentExtraction]]) -> ShipmentFacts:
    """docs: list of (filename, page_texts, extraction)."""
    facts = ShipmentFacts()
    for filename, pages, ex in docs:
        facts.doc_types[filename] = ex.doc_type.value
        for t in ex.instruction_like_text:
            facts.instruction_like.append((filename, t))
    for name, (kind, priority) in FIELD_SOURCES.items():
        for filename, pages, ex in docs:
            if ex.doc_type not in priority:
                continue
            g = ground(name, _raw_field(ex, name, ex.doc_type), pages, kind)
            if g.status == "ABSENT":
                continue
            if not g.ok:
                facts.rejected.append(Grounded(f"{name}@{filename}", g.value, g.status, g.page_no, g.quote, g.reason))
                continue
            fact = Fact(g.value, filename, g.page_no, g.quote)
            facts.per_doc.setdefault(name, []).append((ex.doc_type.value, filename, fact))
        cands = facts.per_doc.get(name, [])
        cands.sort(key=lambda c: priority.index(DocType(c[0])))
        if cands:
            facts.fields[name] = cands[0][2]
    # line items: invoice first, then PO, then spec
    for preferred in (DocType.COMMERCIAL_INVOICE, DocType.PURCHASE_ORDER, DocType.PRODUCT_SPEC):
        for filename, pages, ex in docs:
            if ex.doc_type != preferred or not ex.line_items:
                continue
            for i, li in enumerate(ex.line_items):
                def g(f, q, kind="text", _p=pages, _fn=filename, _i=i):
                    r = ground(f"line{_i}.{f}@{_fn}", q, _p, kind)
                    if r.status in ("UNGROUNDED", "INCONSISTENT"):
                        facts.rejected.append(r)
                        return Fact(None)
                    return Fact(r.value, _fn, r.page_no, r.quote) if r.ok else Fact(None)
                facts.line_items.append(LineFact(g("description", li.description), g("model", li.model),
                                                 g("quantity", li.quantity, "number"), g("hs_code", li.hs_code),
                                                 g("indian_standard", li.indian_standard), filename))
        if facts.line_items:
            break
    _standard_backstop(facts, docs)
    # product models/quantities per line index from every document, for reconciliation (compared per line, not pooled)
    for filename, pages, ex in docs:
        if ex.line_items and ex.doc_type.value in ("PURCHASE_ORDER", "COMMERCIAL_INVOICE", "PRODUCT_SPEC"):
            facts.line_counts[filename] = len(ex.line_items)
        for i, li in enumerate(ex.line_items):
            r = ground(f"model@{filename}#{i}", li.model, pages)
            if r.ok:
                facts.per_doc.setdefault(f"model#{i}", []).append((ex.doc_type.value, filename, Fact(r.value, filename, r.page_no, r.quote)))
            r = ground(f"qty@{filename}#{i}", li.quantity, pages, "number")
            if r.ok:
                facts.per_doc.setdefault(f"quantity#{i}", []).append((ex.doc_type.value, filename, Fact(r.value, filename, r.page_no, r.quote)))
        if ex.doc_type == DocType.BIS_CERTIFICATE:
            for q in ex.licence_products:
                r = ground("licence_product", q, pages)
                if r.ok:
                    facts.licence_products.append(Fact(r.value, filename, r.page_no, r.quote))
    return facts
