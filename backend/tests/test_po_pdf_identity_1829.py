"""The printed purchase order carries the buyer, the supplier's address, and a place to sign (#1829).

The page was a table with an order number: no pharmacy name or address, no supplier address or contact, no signature
or stamp area. A supplier cannot act on that, and the document that a pharmacy hands over should say who is buying.

The letterhead is the same (label, value) block the credit note and the customer statement print, built from the same
settings and the same ETA config, so the three documents cannot drift apart. An empty ("", "") row draws the hairline
between the buyer and the party the paper is addressed to.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_po_identity_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'po.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import joinedload  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, PurchaseOrder, Supplier  # noqa: E402
from app.shared.pdf import pharmacy_identity  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing import purchases_service  # noqa: E402
from app.modules.purchasing.purchases_service import (  # noqa: E402
    po_document_identity, po_document_signature, po_document_subtitle,
)
from app.shared.pdf import build_pdf_report  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def flat(rows):
    """The identity rows as one searchable string, labels and values together."""
    return " · ".join(f"{label} {value}" for label, value in rows)


class PrintedPurchaseOrderIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).first()
            cls.med_id = med.id
            sup = db.query(Supplier).first()
            sup.address = "9 Nile Corniche, Cairo"
            sup.phone = "0223456789"
            sup.contact_person = "Mr. Adel"
            sup.tax_id = "555-777-999"
            cls.sup_id = sup.id
            cls.sup_name = sup.name_en
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        cls.branch_id = cls.c.get("/api/auth/me", headers=cls.h).json()["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def order(self):
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": self.sup_id, "branch_id": self.branch_id,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": 6, "unit_cost": 10.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def pdf(self, po_id, lang=""):
        url = f"/api/purchases/{po_id}/pdf" + (f"?lang={lang}" if lang else "")
        r = self.c.get(url, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.content.startswith(b"%PDF"), "the endpoint still answers a PDF")
        return r.content

    def po(self, po_id):
        db = SessionLocal()
        try:
            return (db.query(PurchaseOrder)
                    .options(joinedload(PurchaseOrder.branch), joinedload(PurchaseOrder.supplier))
                    .filter(PurchaseOrder.id == po_id).first())
        finally:
            db.close()

    def test_the_letterhead_names_the_buyer_and_the_supplier(self):
        po = self.po(self.order())
        settings = {"pharmacy_name_en": "Al Nour Pharmacy", "pharmacy_name_ar": "صيدلية النور", "tax_number": "774552901"}
        rows = po_document_identity(po, "en", settings)
        text = flat(rows)
        self.assertIn("Al Nour Pharmacy", text, f"the buyer has to be named: {rows}")
        self.assertIn(po.branch.address or "Ismailia", text, f"and where they are: {rows}")
        self.assertIn("774552901", text, "the tax number belongs on it")
        self.assertIn("9 Nile Corniche", text, f"the supplier's address has to be on it: {rows}")
        self.assertIn("Mr. Adel", text, "and who to ask for")
        self.assertIn("555-777-999", text, "the supplier's tax number too")

    def test_the_buyer_block_is_the_one_the_other_documents_print(self):
        """One identity implementation: the order, the credit note and the statement all print the same buyer block,
        so a change to the pharmacy's address or tax number lands on all three at once."""
        po = self.po(self.order())
        settings = {"pharmacy_name_en": "Al Nour Pharmacy", "tax_number": "774552901"}
        rows = po_document_identity(po, "en", settings)
        buyer = _identity(settings, po.branch, "en")
        self.assertEqual(rows[:len(buyer)], buyer, f"the buyer block has to be the shared one: {rows}")

    def test_the_buyer_block_prints_the_address_and_the_phone(self):
        """QC: the pharmacy block has to carry where it is and how to reach it, not just the name and the tax number.
        The supplier's block next to it prints its own address and phone, so a buyer block without them reads as the
        lesser half of the document. The values are the branch's ETA address parts and the pharmacy's phone."""
        po = self.po(self.order())
        branch_id = po.branch_id
        settings = {
            "pharmacy_name_ar": "صيدلية النور", "pharmacy_name_en": "Al Nour Pharmacy",
            "tax_number": "774552901",
            f"eta_branch_street_{branch_id}": "12 El Geish St.",
            f"eta_branch_building_{branch_id}": "Building 4",
            f"eta_branch_region_city_{branch_id}": "Ismailia",
            f"eta_branch_governorate_{branch_id}": "Ismailia",
            f"phone_{branch_id}": "064 391 2288",
        }
        rows = dict(po_document_identity(po, "en", settings))
        self.assertEqual(rows.get("Address"), "12 El Geish St., Building 4, Ismailia, Ismailia",
                         f"the branch address has to be printed: {rows}")
        self.assertEqual(rows.get("Phone"), "064 391 2288", f"and the phone next to it: {rows}")
        # and the supplier block still carries its own, under its own labels
        self.assertEqual(rows.get("Supplier address"), "9 Nile Corniche, Cairo", rows)
        self.assertEqual(rows.get("Supplier phone"), "0223456789", rows)

    def test_the_arabic_letterhead_says_it_in_arabic(self):
        po = self.po(self.order())
        settings = {"pharmacy_name_en": "Al Nour Pharmacy", "pharmacy_name_ar": "صيدلية النور"}
        rows = po_document_identity(po, "ar", settings)
        text = flat(rows)
        self.assertIn("صيدلية النور", text)
        self.assertIn("إلى", text)

    def test_the_page_leaves_room_to_sign(self):
        self.assertIn("Supplier signature and stamp", " ".join(po_document_signature("en")))
        self.assertIn("Prepared by", " ".join(po_document_signature("en")))
        self.assertIn("توقيع المورد والختم", " ".join(po_document_signature("ar")))

    def test_the_identity_and_signature_reach_the_page(self):
        bare = build_pdf_report("Purchase order PO-1", "Date: 1/12/2026", ["A", "B"], [["1", "2"]])
        full = build_pdf_report("Purchase order PO-1", "Date: 1/12/2026", ["A", "B"], [["1", "2"]],
                                identity=[("Seller", "Al Nour Pharmacy"), ("", ""), ("Supplier", "Adel Ltd")],
                                signature=["Prepared by: ____"])
        self.assertNotEqual(bare, full, "the identity and signature lines have to be on the page, not dropped")

    def test_the_subtitle_carries_two_named_dates_and_not_the_supplier(self):
        """The page opened with "supplier · branch · date" above the letterhead, so it read as if the supplier
        had issued the order. The supplier belongs below the buyer, under "Supplier:". And an order is not a
        period: it is placed on one date and delivered on another, each printed under its own name."""
        po = self.po(self.order())
        subtitle = po_document_subtitle(po, "en")
        supplier_name = po.supplier.name_en
        self.assertNotIn(supplier_name, subtitle, f"the supplier is not the one issuing the order: {subtitle!r}")
        self.assertNotIn(po.branch.name_en, subtitle, f"and the branch is named in the letterhead below: {subtitle!r}")
        self.assertIn("Order date:", subtitle, f"the order's own date has to stay on it: {subtitle!r}")
        self.assertIn("Expected delivery:", subtitle, f"and the day the supplier is working to: {subtitle!r}")
        self.assertNotIn("from", subtitle.lower(), f"an order is not a period: {subtitle!r}")
        self.assertNotIn("الفترة", po_document_subtitle(po, "ar"), "nor in the Arabic page")

    def test_the_page_opens_with_the_buyer_and_names_the_supplier_below(self):
        captured = {}

        def probe(title, subtitle, headers, rows, lang="en", identity=None, signature=None, period=None, extra=None):
            captured.update(title=title, subtitle=subtitle, identity=list(identity or []), signature=signature,
                            period=period)
            return b"%PDF-1.4\n%%EOF\n"

        original = purchases_service.build_pdf_report
        purchases_service.build_pdf_report = probe
        try:
            self.pdf(self.order())
        finally:
            purchases_service.build_pdf_report = original

        identity = captured["identity"]
        self.assertTrue(identity, "the letterhead has to reach the page")
        self.assertIsNone(captured["period"], "an order has two named dates, not a period")
        # what the reader meets, in the order the page prints it: subtitle first, then the letterhead
        page = [captured["subtitle"]] + [f"{label} {value}" for label, value in identity]
        supplier_name = self.sup_name
        first_supplier = next((i for i, line in enumerate(page) if supplier_name in line), None)
        self.assertIsNotNone(first_supplier, f"the supplier has to be named: {page}")
        self.assertTrue(page[first_supplier].startswith("Supplier"),
                        f"the first time the supplier is named it must be under its own label, below the buyer: {page}")
        self.assertIn("PharmaCore Care Pharmacy", page[1],
                      f"the buyer opens the letterhead, not the supplier: {page}")
        self.assertEqual(identity[first_supplier - 2], ("", ""),
                         f"the supplier's block is separated from the buyer's, so its tax number cannot read as ours: {identity}")

    def test_the_endpoint_prints_a_page(self):
        body = self.pdf(self.order())
        self.assertGreater(len(body), 5000)
        self.pdf(self.order(), "ar")


def _identity(settings, branch=None, lang="en"):
    """The identity block, with the ETA config resolved the way the documents resolve it.

    shared/pdf.py takes the config from its caller because shared/ may not import a module at all
    (tests/test_architecture_layout.py reads every import, local ones included), so a test that asks the block
    directly has to hand the config in too - otherwise it asks a different question than the paper does.
    """
    from app.modules.finance.einvoice_config import load_config_or_none
    return pharmacy_identity(settings, branch, lang, eta_cfg=load_config_or_none(settings, branch))
