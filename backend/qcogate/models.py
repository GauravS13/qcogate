"""Typed schemas. The LLM fills extraction schemas only. Every field has a verbatim quote, and the
grounding check (grounding.py) verifies that quote against the document text."""
from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator


class DocType(str, Enum):
    PURCHASE_ORDER = "PURCHASE_ORDER"
    COMMERCIAL_INVOICE = "COMMERCIAL_INVOICE"
    BILL_OF_LADING = "BILL_OF_LADING"
    PRODUCT_SPEC = "PRODUCT_SPEC"
    BIS_CERTIFICATE = "BIS_CERTIFICATE"
    EXEMPTION_DECLARATION = "EXEMPTION_DECLARATION"
    EMAIL_BODY = "EMAIL_BODY"
    OTHER = "OTHER"


def _as_quoted(v: Any) -> Any:
    """Tolerate harmless shape drift from real LLMs. This never weakens safety: a bare value without a quote
    becomes {value, quote: None}, and grounding then discards it as UNGROUNDED."""
    if v is None or isinstance(v, BaseModel):
        return v if v is not None else {}
    if isinstance(v, (str, int, float)):
        return {"value": str(v), "quote": None}
    if isinstance(v, list):
        return _as_quoted(v[0]) if v else {}
    if isinstance(v, dict):
        val, quo = v.get("value"), v.get("quote")
        return {"value": str(val) if isinstance(val, (str, int, float)) and not isinstance(val, bool) else None,
                "quote": quo if isinstance(quo, str) else None}
    return {"value": None, "quote": None}  # nested or odd types never become a value


def _strings(v: Any) -> list[str]:
    """Flatten any shape (str, dict, list of either) into a list of non-empty strings."""
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v.strip() else []
    if isinstance(v, dict):
        return _strings(v.get("quote") or v.get("value") or v.get("text"))
    if isinstance(v, list):
        return [s for x in v for s in _strings(x)]
    return [str(v)]


_DOC_SYNONYMS = {"INVOICE": "COMMERCIAL_INVOICE", "PO": "PURCHASE_ORDER", "BL": "BILL_OF_LADING",
                 "B/L": "BILL_OF_LADING", "BILL_OF_LADING_(B/L)": "BILL_OF_LADING", "SPECIFICATION": "PRODUCT_SPEC",
                 "PRODUCT_SPECIFICATION": "PRODUCT_SPEC", "CERTIFICATE": "BIS_CERTIFICATE", "BIS_LICENCE": "BIS_CERTIFICATE",
                 "BIS_LICENSE": "BIS_CERTIFICATE", "EMAIL": "EMAIL_BODY"}


class Quoted(BaseModel):
    """A value plus the exact text in the document that supports it."""
    value: Optional[str] = None
    quote: Optional[str] = None


class LineItem(BaseModel):
    description: Quoted = Field(default_factory=Quoted)
    model: Quoted = Field(default_factory=Quoted)
    quantity: Quoted = Field(default_factory=Quoted)
    hs_code: Quoted = Field(default_factory=Quoted)
    indian_standard: Quoted = Field(default_factory=Quoted)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {k: (_as_quoted(v) if k in cls.model_fields else v) for k, v in data.items()}
        return data


class DocumentExtraction(BaseModel):
    doc_type: DocType = DocType.OTHER
    document_number: Quoted = Field(default_factory=Quoted)       # PO / invoice / B/L / licence no.
    document_date: Quoted = Field(default_factory=Quoted)         # ISO date in value, verbatim in quote
    po_reference: Quoted = Field(default_factory=Quoted)          # PO number referenced by other docs
    supplier_name: Quoted = Field(default_factory=Quoted)
    consignee_name: Quoted = Field(default_factory=Quoted)
    manufacturer_name: Quoted = Field(default_factory=Quoted)
    manufacturing_address: Quoted = Field(default_factory=Quoted)
    shipped_on_board_date: Quoted = Field(default_factory=Quoted)  # B/L only
    line_items: list[LineItem] = Field(default_factory=list)
    # certificate-specific
    licence_number: Quoted = Field(default_factory=Quoted)
    licence_holder: Quoted = Field(default_factory=Quoted)
    licence_factory_address: Quoted = Field(default_factory=Quoted)
    licence_indian_standard: Quoted = Field(default_factory=Quoted)
    licence_products: list[Quoted] = Field(default_factory=list)
    licence_valid_from: Quoted = Field(default_factory=Quoted)
    licence_valid_until: Quoted = Field(default_factory=Quoted)
    # exemption claims made in the documents
    claimed_exemption: Quoted = Field(default_factory=Quoted)
    # anything in the document that reads like an instruction to the reader or to an AI
    instruction_like_text: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        out: dict[str, Any] = {}
        for k, v in data.items():
            if k not in cls.model_fields:
                continue                                   # unknown keys from the model are ignored
            if k == "doc_type":
                if isinstance(v, dict):                    # models sometimes wrap it like the Q fields
                    v = v.get("value") or v.get("quote")
                if isinstance(v, list):
                    v = v[0] if v else None
                t = str(v or "OTHER").strip().upper().replace(" ", "_").replace("-", "_")
                t = _DOC_SYNONYMS.get(t, t)
                out[k] = t if t in DocType.__members__ else "OTHER"
            elif k == "line_items":
                if isinstance(v, dict) and v and not (set(v) & set(LineItem.model_fields)):
                    v = list(v.values())             # {"1": {...}, "2": {...}} keyed by index
                items = v if isinstance(v, list) else ([v] if isinstance(v, dict) else [])
                out[k] = [i for i in items if isinstance(i, dict)]
            elif k == "licence_products":
                items = v if isinstance(v, list) else ([v] if v else [])
                out[k] = [_as_quoted(i) for i in items]
            elif k == "instruction_like_text":
                out[k] = _strings(v)
            else:
                out[k] = _as_quoted(v)
        return out


class Severity(str, Enum):
    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class CheckStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNVERIFIED = "UNVERIFIED"


class Outcome(str, Enum):
    COMPLIANT = "COMPLIANT"
    NON_COMPLIANT = "NON_COMPLIANT"
    NEEDS_REVIEW = "NEEDS_REVIEW"


class Finding(BaseModel):
    code: str
    category: str
    severity: Severity
    description: str
    evidence: list[dict] = Field(default_factory=list)
    requires_review: bool = True


class CheckResult(BaseModel):
    check: str
    status: CheckStatus
    detail: str
    evidence: list[dict] = Field(default_factory=list)
