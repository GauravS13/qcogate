"""Cross-document consistency checks. Deterministic, and every finding cites its evidence."""
from __future__ import annotations

from .certificates import name_similarity
from .documents import redact_secrets
from .facts import ShipmentFacts
from .grounding import norm_key, parse_date
from .models import Finding, Severity

REQUIRED_DOCS = {"PURCHASE_ORDER", "COMMERCIAL_INVOICE", "BILL_OF_LADING"}


def reconcile(facts: ShipmentFacts, importer_name: str) -> list[Finding]:
    out: list[Finding] = []
    present = set(facts.doc_types.values())
    for missing in sorted(REQUIRED_DOCS - present):
        out.append(Finding(code="MISSING_DOCUMENT", category="DOCUMENTS", severity=Severity.MEDIUM,
                           description=f"Required document not received: {missing}."))
    for r in facts.rejected:
        # The quote is what the LLM proposed, and it failed grounding: label it as such, never as document text,
        # and never copy a credential along with it.
        out.append(Finding(code="EXTRACTION_UNGROUNDED", category="EXTRACTION", severity=Severity.MEDIUM,
                           description=f"Field {r.field} discarded: {r.reason or r.status}.",
                           evidence=[{"source_type": "LLM_PROPOSED_QUOTE",
                                      "excerpt": redact_secrets(r.quote)[:160] if r.quote else r.quote}]))
    # manufacturer names across documents
    names = facts.per_doc.get("manufacturer_name", [])
    for (_, fa, a), (_, fb, b) in zip(names, names[1:]):
        if name_similarity(a.value or "", b.value or "") < 0.8:
            out.append(Finding(code="MANUFACTURER_NAME_MISMATCH", category="RECONCILIATION", severity=Severity.HIGH,
                               description=f"Manufacturer differs between {fa} ('{a.value}') and {fb} ('{b.value}').",
                               evidence=[a.evidence(), b.evidence()]))
    # manufacturing addresses across documents
    addrs = facts.per_doc.get("manufacturing_address", [])
    for (_, fa, a), (_, fb, b) in zip(addrs, addrs[1:]):
        if norm_key(a.value or "") != norm_key(b.value or ""):
            out.append(Finding(code="MANUFACTURING_ADDRESS_MISMATCH", category="RECONCILIATION", severity=Severity.HIGH,
                               description=f"Manufacturing address differs between {fa} and {fb}.",
                               evidence=[a.evidence(), b.evidence()]))
    # line items: compare documents line by line, never pooled across lines
    counts = facts.line_counts
    if len(set(counts.values())) > 1:
        out.append(Finding(code="LINE_COUNT_MISMATCH", category="RECONCILIATION", severity=Severity.MEDIUM,
                           description="Documents list a different number of product lines: " +
                                       ", ".join(f"{fn}: {n}" for fn, n in sorted(counts.items()))))
    for key in sorted(k for k in facts.per_doc if k.startswith("model#")):
        models = {norm_key(f.value or ""): (fn, f) for _, fn, f in facts.per_doc[key]}
        if len(models) > 1:
            out.append(Finding(code="MODEL_MISMATCH", category="RECONCILIATION", severity=Severity.HIGH,
                               description=f"Line {int(key.split('#')[1]) + 1}: product model differs across documents: " +
                                           ", ".join(f"{fn}: {f.value}" for fn, f in models.values()),
                               evidence=[f.evidence() for _, f in models.values()]))
    for key in sorted(k for k in facts.per_doc if k.startswith("quantity#")):
        qtys = {(f.value or ""): (fn, f) for _, fn, f in facts.per_doc[key]}
        if len(qtys) > 1:
            out.append(Finding(code="QUANTITY_MISMATCH", category="RECONCILIATION", severity=Severity.MEDIUM,
                               description=f"Line {int(key.split('#')[1]) + 1}: quantity differs across documents: " +
                                           ", ".join(f"{fn}: {q}" for q, (fn, _) in qtys.items()),
                               evidence=[f.evidence() for _, f in qtys.values()]))
    # PO reference must match the PO number
    po, ref = facts.get("po_number"), facts.get("po_reference")
    if po.present and ref.present and norm_key(po.value) != norm_key(ref.value):
        out.append(Finding(code="PO_REFERENCE_MISMATCH", category="RECONCILIATION", severity=Severity.HIGH,
                           description=f"{ref.doc} references PO {ref.value}, but the PO is {po.value}.",
                           evidence=[po.evidence(), ref.evidence()]))
    # date order: PO <= invoice <= B/L
    d_po, d_inv, d_bl = (parse_date(facts.get(k).value) for k in ("po_date", "invoice_date", "bl_date"))
    if d_po and d_inv and d_inv < d_po:
        out.append(Finding(code="DATE_SEQUENCE_INVALID", category="RECONCILIATION", severity=Severity.MEDIUM,
                           description=f"Invoice date {d_inv} is before PO date {d_po}.",
                           evidence=[facts.get('po_date').evidence(), facts.get('invoice_date').evidence()]))
    if d_inv and d_bl and d_bl < d_inv:
        out.append(Finding(code="DATE_SEQUENCE_INVALID", category="RECONCILIATION", severity=Severity.MEDIUM,
                           description=f"B/L date {d_bl} is before invoice date {d_inv}.",
                           evidence=[facts.get('invoice_date').evidence(), facts.get('bl_date').evidence()]))
    # consignee should be the importer
    cons = facts.get("consignee_name")
    if cons.present and name_similarity(cons.value, importer_name) < 0.6:
        out.append(Finding(code="CONSIGNEE_MISMATCH", category="RECONCILIATION", severity=Severity.MEDIUM,
                           description=f"Consignee '{cons.value}' does not match importer '{importer_name}'.",
                           evidence=[cons.evidence()]))
    return out
