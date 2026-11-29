"""Certificate verification against a dated licensee registry snapshot.

There are five separate checks, each PASS, FAIL or UNVERIFIED. A licence that appears in a list
is never treated as covering every product or factory. A BIS FMCS licence covers marking at the
manufacturer's own premises, and separate licences are needed per product/IS and per factory.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .grounding import norm, norm_key, parse_date, standard_no
from .models import CheckResult, CheckStatus

_STOP = {"co", "co.", "ltd", "ltd.", "limited", "company", "the", "pvt", "private", "inc", "corp",
         "corporation", "llc", "gmbh", "and", "&", "of", "demo"}
_ADDR_STOP = {"road", "rd", "street", "st", "no", "no.", "building", "bldg", "floor", "province", "district",
              "city", "china", "prc", "india", "zone", "industrial", "park", "unit", "plant"}


@dataclass
class RegistryEntry:
    licence_number: str
    holder_name: str
    factory_address: str
    country: str
    indian_standard: str
    products: list[str]
    valid_from: str | None
    valid_until: str | None
    source: dict
    status: str = "Operative"


def load_licensees(reg_dir: Path) -> list[RegistryEntry]:
    out: list[RegistryEntry] = []
    for f in sorted((reg_dir / "licensees").glob("*.json")):
        raw = json.loads(f.read_text(encoding="utf-8"))
        src = {**raw.get("source", {}), "file": f.name}
        for e in raw.get("entries", []):
            out.append(RegistryEntry(source=src, **e))
    return out


def _tokens(s: str, stop: set[str]) -> set[str]:
    # keep single digits ("Building 3" vs "Building 8"), drop single letters
    return {t for t in re.split(r"[^a-z0-9]+", norm(s)) if t and t not in stop and (len(t) > 1 or t.isdigit())}


def standard_number(s: str | None) -> str | None:
    """'IS 1660:2024' or '1660:2024' -> '1660'. Compares the standard number, not the version year."""
    return standard_no(s)


def model_covered(model: str, products: list[str]) -> bool:
    """Whole-token match: 'A1' must not match 'BA123'."""
    key = norm_key(model)
    if not key:
        return False
    return any(key == norm_key(tok) for p in products for tok in re.split(r"[\s,;/()]+", p) if tok)


def name_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a, _STOP), _tokens(b, _STOP)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def address_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a, _ADDR_STOP), _tokens(b, _ADDR_STOP)
    return len(ta & tb) / len(ta | tb) if ta and tb else 0.0


def _ev(entry: RegistryEntry, field: str) -> dict:
    return {"source_type": entry.source.get("source_type", "UNKNOWN"), "source_ref": entry.source.get("file"),
            "retrieved_at": entry.source.get("retrieved_at"), "url": entry.source.get("url"),
            "excerpt": f"{entry.licence_number}: {field}"}


def verify_certificate(*, licence_number: str | None, claimed_manufacturer: str | None,
                       manufacturing_address: str | None, required_standard: str,
                       product_description: str | None, product_model: str | None,
                       relevant_date: date | None, registry: list[RegistryEntry]) -> tuple[list[CheckResult], RegistryEntry | None]:
    if not licence_number:
        return [CheckResult(check="LICENCE_EXISTS", status=CheckStatus.FAIL,
                            detail="No licence number found in the shipment documents.")], None
    entry = next((e for e in registry if norm_key(e.licence_number) == norm_key(licence_number)), None)
    if entry is None:
        # Not finding a licence in our snapshot does not prove it's invalid, so this is UNVERIFIED, not FAIL.
        return [CheckResult(check="LICENCE_EXISTS", status=CheckStatus.UNVERIFIED,
                            detail=f"Licence {licence_number} not found in the registry snapshot; a missing "
                                   "record is not proof of invalidity.")], None
    results = [CheckResult(check="LICENCE_EXISTS", status=CheckStatus.PASS,
                           detail=f"Licence {entry.licence_number} found ({entry.source.get('source_type')}).",
                           evidence=[_ev(entry, "listed")])]
    # manufacturer
    if not claimed_manufacturer:
        results.append(CheckResult(check="MANUFACTURER_MATCH", status=CheckStatus.UNVERIFIED,
                                   detail="Manufacturer not established from shipment documents."))
    else:
        sim = name_similarity(claimed_manufacturer, entry.holder_name)
        status = CheckStatus.PASS if sim >= 0.8 else CheckStatus.FAIL if sim < 0.4 else CheckStatus.UNVERIFIED
        results.append(CheckResult(check="MANUFACTURER_MATCH", status=status,
                                   detail=f"Shipment manufacturer '{claimed_manufacturer}' vs licence holder "
                                          f"'{entry.holder_name}' (similarity {sim:.2f}).",
                                   evidence=[_ev(entry, f"holder={entry.holder_name}")]))
    # facility
    if not manufacturing_address:
        results.append(CheckResult(check="FACILITY_MATCH", status=CheckStatus.UNVERIFIED,
                                   detail="Manufacturing address not established from shipment documents."))
    else:
        sim = address_similarity(manufacturing_address, entry.factory_address)
        status = CheckStatus.PASS if sim >= 0.6 else CheckStatus.FAIL if sim < 0.3 else CheckStatus.UNVERIFIED
        results.append(CheckResult(check="FACILITY_MATCH", status=status,
                                   detail=f"Goods made at '{manufacturing_address}'; licence covers "
                                          f"'{entry.factory_address}' (similarity {sim:.2f}). A licence covers "
                                          "its own factory premises only.",
                                   evidence=[_ev(entry, f"factory={entry.factory_address}")]))
    # product + standard
    req_no, lic_no = standard_number(required_standard), standard_number(entry.indian_standard)
    std_ok = req_no is not None and req_no == lic_no
    model_listed = bool(product_model) and model_covered(product_model, entry.products)
    lists_models = entry.source.get("source_type") != "BIS_FMCS_SNAPSHOT"  # the BIS list gives descriptions, not models
    if not std_ok:
        results.append(CheckResult(check="SCOPE_MATCH", status=CheckStatus.FAIL,
                                   detail=f"Licence standard {entry.indian_standard} differs from required {required_standard}.",
                                   evidence=[_ev(entry, f"IS={entry.indian_standard}")]))
    elif not lists_models:
        results.append(CheckResult(check="SCOPE_MATCH", status=CheckStatus.UNVERIFIED,
                                   detail=f"Standard {entry.indian_standard} matches. The BIS FMCS list gives a product "
                                          f"description ('{(entry.products or ['-'])[0][:120]}'), not model numbers, so "
                                          "coverage of the shipped model needs the licence's variety details.",
                                   evidence=[_ev(entry, f"IS={entry.indian_standard}")]))
    elif entry.products and product_model and not model_listed:
        results.append(CheckResult(check="SCOPE_MATCH", status=CheckStatus.FAIL,
                                   detail=f"Model {product_model} is not among the licensed products {entry.products}.",
                                   evidence=[_ev(entry, f"products={entry.products}")]))
    elif model_listed:
        results.append(CheckResult(check="SCOPE_MATCH", status=CheckStatus.PASS,
                                   detail=f"Standard {entry.indian_standard} and model {product_model} covered.",
                                   evidence=[_ev(entry, f"products={entry.products}")]))
    else:
        results.append(CheckResult(check="SCOPE_MATCH", status=CheckStatus.UNVERIFIED,
                                   detail="Standard matches but product/model coverage cannot be established."))
    # validity on the relevant date
    vf, vu = parse_date(entry.valid_from), parse_date(entry.valid_until)
    if relevant_date is None or vu is None:
        results.append(CheckResult(check="VALID_ON_DATE", status=CheckStatus.UNVERIFIED,
                                   detail="Validity period or relevant shipment date unknown."))
    else:
        ok = (vf is None or vf <= relevant_date) and relevant_date <= vu
        results.append(CheckResult(check="VALID_ON_DATE", status=CheckStatus.PASS if ok else CheckStatus.FAIL,
                                   detail=f"Licence valid {entry.valid_from or '?'} to {entry.valid_until}; relevant "
                                          f"date {relevant_date.isoformat()}.", evidence=[_ev(entry, "validity")]))
    return results, entry
