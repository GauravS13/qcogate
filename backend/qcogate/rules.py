"""Deterministic compliance decision engine. The LLM never reaches a decision here.

The rules fail closed:
- UNKNOWN never becomes COMPLIANT.
- SOURCE_UNAVAILABLE / UNVERIFIED never become VERIFIED.
- A missing date never becomes EXEMPT.
- Any unresolved MEDIUM+ finding blocks COMPLIANT.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .certificates import RegistryEntry, verify_certificate
from .facts import Fact, LineFact, ShipmentFacts
from .grounding import norm, parse_date
from .models import CheckResult, CheckStatus, Finding, Outcome, Severity
from .regulatory import ProductMatch, QCORecord, in_force, match_line_item

BLOCKING = {Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL}


@dataclass
class LineAssessment:
    description: str | None
    model: str | None
    status: str                     # NOT_IN_SCOPE | NOT_YET_MANDATORY | EXEMPT | CERTIFIED | NON_COMPLIANT | NEEDS_REVIEW
    qco: dict | None = None
    checks: list[CheckResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class Decision:
    outcome: Outcome
    evaluated_as_of: str
    lines: list[LineAssessment]
    findings: list[Finding]
    regulatory_notes: list[str]

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome.value, "evaluated_as_of": self.evaluated_as_of,
            "regulatory_notes": self.regulatory_notes,
            "lines": [{"description": l.description, "model": l.model, "status": l.status, "qco": l.qco,
                       "notes": l.notes, "checks": [c.model_dump(mode="json") for c in l.checks]} for l in self.lines],
            "findings": [f.model_dump(mode="json") for f in self.findings],
        }


# ---- exemptions (provisos to cl.2 of S.O. 219(E) / S.O. 5624(E), wording verified against the Gazette) ----
def classify_exemption(text: str) -> str | None:
    t = norm(text)
    if "research" in t or "r&d" in t or "r & d" in t:
        return "P5_RND_200"
    if "filled" in t:
        return "P4_FILLED_GOODS"
    if "export" in t:
        return "P1_DOMESTIC_EXPORT"
    if "stock" in t:
        return "P3_DECLARED_STOCK"
    return None


def evaluate_exemption(claim: Fact, line: LineFact, impl_date: date | None, import_dates: list[date],
                       doc_types: set[str]) -> tuple[str, str]:
    """Returns (status, reason). status: SUPPORTED | NOT_ESTABLISHED | UNKNOWN."""
    if not claim.present:
        return "NOT_ESTABLISHED", "no exemption claimed"
    kind = classify_exemption(claim.value)
    qty = float(line.quantity.value) if line.quantity.present else None
    if kind == "P1_DOMESTIC_EXPORT":
        return "NOT_ESTABLISHED", "P1 covers goods manufactured domestically for export; it does not cover imports."
    if kind == "P5_RND_200":
        if qty is None:
            return "UNKNOWN", "P5 (R&D): quantity not established."
        if qty > 200:
            return "NOT_ESTABLISHED", f"P5 (R&D) allows 200 units per year; this shipment has {qty:g}."
        return "UNKNOWN", ("P5 (R&D): quantity within 200, but the conditions (importer is a manufacturer, not sold "
                           "commercially, disposed of as scrap, year-wise record to Central Government, annual total) "
                           "cannot be verified from shipment documents.")
    if kind == "P4_FILLED_GOODS":
        desc = norm(line.description.value or "")
        if "filled" in desc:
            return "UNKNOWN", "P4 (filled goods): description mentions filled goods; confirm with the importer."
        return "NOT_ESTABLISHED", "P4 claimed, but the product description does not show goods filled with material."
    if kind == "P3_DECLARED_STOCK":
        if impl_date is None or not import_dates:
            return "UNKNOWN", "P3 (declared stock): implementation or import date unknown."
        if all(d >= impl_date for d in import_dates):
            return "NOT_ESTABLISHED", "P3 covers goods imported before the implementation date; this import is not."
        if "EXEMPTION_DECLARATION" not in doc_types:
            return "NOT_ESTABLISHED", "P3 requires a CA-certified declaration to BIS; none was received."
        return "UNKNOWN", "P3: a declaration was received, but its CA certification and BIS filing need human verification."
    return "UNKNOWN", f"Exemption claim not recognised as any proviso of the order: '{claim.value[:80]}'."


# ---- main decision ---------------------------------------------------------------------------
def decide(*, facts: ShipmentFacts, records: list[QCORecord], registry: list[RegistryEntry],
           as_of: date, pre_findings: list[Finding]) -> Decision:
    findings = list(pre_findings)
    reg_notes: list[str] = []
    bl_date = parse_date(facts.get("bl_date").value)
    # For imports, the relevant date is the import date. The Bill of Entry date is rarely in supplier documents,
    # so evaluate on both the B/L date and as_of. If the two disagree, a human decides.
    import_dates = sorted({d for d in (bl_date, as_of) if d})
    if bl_date is None:
        findings.append(Finding(code="IMPORT_DATE_UNKNOWN", category="DATES", severity=Severity.MEDIUM,
                                description="Shipped-on-board date not established; applicability is evaluated on "
                                            f"the evaluation date {as_of} only."))
    lines: list[LineAssessment] = []
    if not facts.line_items:
        findings.append(Finding(code="NO_PRODUCT_LINES", category="PRODUCT", severity=Severity.HIGH,
                                description="No product line items could be established from the documents."))
    for li in facts.line_items:
        lines.append(_assess_line(li, facts, records, registry, import_dates, findings, reg_notes))

    statuses = {l.status for l in lines}
    blocking = [f for f in findings if f.severity in BLOCKING and f.requires_review]
    if "NON_COMPLIANT" in statuses:
        outcome = Outcome.NON_COMPLIANT
    elif not lines or "NEEDS_REVIEW" in statuses or "NOT_IN_SCOPE" in statuses or blocking:
        outcome = Outcome.NEEDS_REVIEW
    else:
        outcome = Outcome.COMPLIANT
    return Decision(outcome, as_of.isoformat(), lines, findings, sorted(set(reg_notes)))


def _assess_line(li: LineFact, facts: ShipmentFacts, records: list[QCORecord], registry: list[RegistryEntry],
                 import_dates: list[date], findings: list[Finding], reg_notes: list[str]) -> LineAssessment:
    la = LineAssessment(li.description.value, li.model.value, "NEEDS_REVIEW")
    standard = li.indian_standard.value or facts.get("licence_indian_standard").value
    # Match the product against the orders in force on each candidate date
    per_date: dict[date, list[ProductMatch]] = {}
    for d in import_dates:
        recs, notes = in_force(records, d)
        reg_notes.extend(notes)
        per_date[d] = match_line_item(recs, li.description.value, standard)
    any_match = next((m for ms in per_date.values() for m in ms), None)
    if any_match is None:
        la.status = "NOT_IN_SCOPE"
        findings.append(Finding(code="OUT_OF_SUPPORTED_SCOPE", category="PRODUCT", severity=Severity.MEDIUM,
                                description=f"'{li.description.value}' did not match any QCO in QCOGate's registry. "
                                            "QCOGate cannot conclude it is unregulated.",
                                evidence=[li.description.evidence()]))
        return la
    m = any_match
    la.qco = {"qco_id": m.record.qco_id, "so_number": m.record.so_number, "gazette_date": m.record.gazette_date,
              "indian_standard": m.product.indian_standard, "product": m.product.description,
              "match_basis": m.basis, "match_confidence": m.confidence}
    if not m.record.primary_verified:
        findings.append(Finding(code="REGULATION_NOT_PRIMARY_VERIFIED", category="REGULATORY", severity=Severity.HIGH,
                                description=f"{m.record.so_number} has not been verified against the Gazette text."))
        return la
    scope_uncertain = m.confidence != "HIGH"
    # Mandatory on each date? Foreign manufacturers: use the general-enterprise column (assumption, recorded).
    la.notes.append("Enterprise category for a foreign manufacturer is not defined by the order; the general-"
                    "enterprise date (columns 5) is applied.")
    mandatory_on: dict[date, bool] = {}
    impl_used: date | None = None
    for d, ms in per_date.items():
        mm = next((x for x in ms if x.product.indian_standard == m.product.indian_standard), None)
        if mm is None:
            mandatory_on[d] = False
            continue
        impl = mm.product.implementation_date("GENERAL")
        if impl is None:  # fail closed: an unknown date never means "not mandatory"
            findings.append(Finding(code="IMPLEMENTATION_DATE_UNKNOWN", category="REGULATORY", severity=Severity.MEDIUM,
                                    description=f"{mm.record.so_number}: no parsable implementation date for "
                                                f"{mm.product.indian_standard}."))
            return la
        impl_used = impl
        mandatory_on[d] = impl <= d
        la.notes.append(f"On {d}: {mm.record.so_number} applies; implementation {impl} -> "
                        f"{'mandatory' if mandatory_on[d] else 'not yet mandatory'}.")
    if scope_uncertain:
        # A keyword-only match blocks a COMPLIANT outcome only when the matched requirement is actually in force.
        blocking = any(mandatory_on.values())
        findings.append(Finding(code="PRODUCT_SCOPE_UNCERTAIN", category="PRODUCT",
                                severity=Severity.MEDIUM if blocking else Severity.INFO,
                                description=f"Matched to {m.product.indian_standard} by description keywords only; "
                                            "no Indian Standard number on the documents."
                                            + ("" if blocking else " Not mandatory on the relevant dates either way."),
                                evidence=[li.description.evidence()], requires_review=blocking))
    if len(set(mandatory_on.values())) > 1:
        findings.append(Finding(code="APPLICABILITY_DATE_SENSITIVE", category="DATES", severity=Severity.MEDIUM,
                                description="Whether the QCO applies depends on the import date (B/L date vs evaluation "
                                            "date); the Bill of Entry date is needed.",
                                evidence=[facts.get("bl_date").evidence()]))
        return la
    if not any(mandatory_on.values()):
        la.status = "NOT_YET_MANDATORY"
        return la
    # Exemptions
    claim = facts.get("claimed_exemption")
    ex_status, ex_reason = evaluate_exemption(claim, li, impl_used, import_dates, set(facts.doc_types.values()))
    if claim.present:
        la.notes.append(f"Exemption: {ex_status}: {ex_reason}")
        if ex_status == "UNKNOWN":
            findings.append(Finding(code="EXEMPTION_UNVERIFIED", category="EXEMPTION", severity=Severity.MEDIUM,
                                    description=ex_reason, evidence=[claim.evidence()]))
            return la
        if ex_status == "SUPPORTED":
            la.status = "EXEMPT"
            return la
    # Certificate
    rel_date = max(import_dates) if import_dates else None
    checks, entry = verify_certificate(
        licence_number=facts.get("licence_number").value,
        claimed_manufacturer=facts.get("manufacturer_name").value,
        manufacturing_address=facts.get("manufacturing_address").value,
        required_standard=m.product.indian_standard,
        product_description=li.description.value, product_model=li.model.value,
        relevant_date=rel_date, registry=registry)
    la.checks = checks
    if entry is not None and entry.source.get("source_type") == "SYNTHETIC_DEMO":
        findings.append(Finding(code="DEMO_REGISTRY_USED", category="CERTIFICATION", severity=Severity.INFO,
                                description="Certificate checked against QCOGate's synthetic demo registry, not the live BIS list.",
                                requires_review=False))
    if entry is not None and (entry.status or "").strip().lower() != "operative":
        checks.append(CheckResult(check="LICENCE_STATUS", status=CheckStatus.UNVERIFIED,
                                  detail=f"Licence status is '{entry.status}', not 'Operative'."))
    # The shipment's certificate copy must agree with the registry entry
    cert_factory = facts.get("licence_factory_address")
    if entry is not None and cert_factory.present:
        from .certificates import address_similarity
        if address_similarity(cert_factory.value, entry.factory_address) < 0.6:
            findings.append(Finding(code="CERTIFICATE_COPY_DISAGREES_WITH_REGISTRY", category="CERTIFICATION",
                                    severity=Severity.HIGH,
                                    description="The factory address on the certificate copy differs from the registry entry.",
                                    evidence=[cert_factory.evidence()]))
    fails = [c for c in checks if c.status == CheckStatus.FAIL]
    unver = [c for c in checks if c.status == CheckStatus.UNVERIFIED]
    for c in fails:
        findings.append(Finding(code=f"CERT_{c.check}_FAILED", category="CERTIFICATION", severity=Severity.HIGH,
                                description=c.detail, evidence=c.evidence))
    for c in unver:
        findings.append(Finding(code=f"CERT_{c.check}_UNVERIFIED", category="CERTIFICATION", severity=Severity.MEDIUM,
                                description=c.detail, evidence=c.evidence))
    if fails:
        la.status = "NON_COMPLIANT"
    elif unver:
        la.status = "NEEDS_REVIEW"
    else:
        la.status = "CERTIFIED"
    return la
