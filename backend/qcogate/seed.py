"""Seed demo master data: one fictional importer, one fictional supplier, open POs.
Every name carries "DEMO" so nothing can be mistaken for a real company."""
from __future__ import annotations

from .db import Database, dumps, utcnow

IMPORTER = {"id": "IMP-DEMO", "name": "DEMO Kitchen Imports Pvt Ltd", "enterprise_category": "GENERAL"}
SUPPLIER = {"id": "SUP-DEMO-BRIGHTPAN", "importer_id": "IMP-DEMO", "name": "DEMO Brightpan Cookware Co., Ltd.",
            "contact_email": "compliance@brightpan.sandbox.test", "known_sender_domains": ["brightpan.sandbox.test"]}
SHIPMENTS = [
    {"id": "SHP-1142", "po_number": "PO-2026-1142", "reference": "Wrought aluminium cookware (kadai)"},
    {"id": "SHP-1187", "po_number": "PO-2026-1187", "reference": "Aluminium beverage cans"},
]


def seed(db: Database) -> bool:
    if db.one("SELECT 1 FROM importers"):
        return False
    now = utcnow()
    with db.transaction() as c:
        c.execute("INSERT INTO importers(id, name, enterprise_category) VALUES (?,?,?)",
                  (IMPORTER["id"], IMPORTER["name"], IMPORTER["enterprise_category"]))
        c.execute("INSERT INTO suppliers(id, importer_id, name, contact_email, known_sender_domains) VALUES (?,?,?,?,?)",
                  (SUPPLIER["id"], SUPPLIER["importer_id"], SUPPLIER["name"], SUPPLIER["contact_email"],
                   dumps(SUPPLIER["known_sender_domains"])))
        for s in SHIPMENTS:
            c.execute("INSERT INTO shipments(id, importer_id, supplier_id, po_number, reference, status, created_at, "
                      "updated_at) VALUES (?,?,?,?,?,?,?,?)",
                      (s["id"], IMPORTER["id"], SUPPLIER["id"], s["po_number"], s["reference"], "OPEN", now, now))
    return True
