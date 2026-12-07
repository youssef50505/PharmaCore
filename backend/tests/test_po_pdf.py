"""The printed purchase order has to say what each quantity counts.

A purchase order is placed in boxes and handed to a supplier. The order carried a bare "20" on every line, so the
supplier (and the pharmacist reading it back) could not tell 20 boxes from 20 strips. The printed document now names
the unit on the line, in the language it is printed in, with Arabic-Indic digits in Arabic, and it prints the total
the order is stored with.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_po_pdf_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'po.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, PurchaseOrder, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing.purchases_service import po_document_rows, _po_number as _ar  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class PrintedPurchaseOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = (db.query(Medicine)
                   .filter(Medicine.requires_prescription == False,  # noqa: E712
                           Medicine.controlled_class == "")
                   .first())
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.sup = cls.c.post("/api/suppliers", headers=cls.admin,
                             json={"name_en": "Printed Order Supplier", "name_ar": "مورد أمر الشراء",
                                   "phone": "01100003333"}).json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def order(self, qty=5, cost=12.5):
        r = self.c.post("/api/purchases", headers=self.admin,
                        json={"supplier_id": self.sup["id"], "branch_id": 1,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": qty,
                                         "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            po = db.get(PurchaseOrder, r.json()["id"])
            _ = [it.medicine for it in po.items]  # load the medicine names the rows print
            _ = po.supplier
            return po
        finally:
            db.close()

    def qty_cells(self, rows):
        return [row[1] for row in rows]

    def test_the_printed_line_says_boxes(self):
        po = self.order(qty=5)
        self.assertIn("5 boxes", self.qty_cells(po_document_rows(po, "en")), po_document_rows(po, "en"))

    def test_one_box_is_printed_as_one_box(self):
        po = self.order(qty=1)
        self.assertIn("1 box", self.qty_cells(po_document_rows(po, "en")))

    def test_the_arabic_order_prints_the_unit_and_arabic_indic_digits(self):
        po = self.order(qty=5)
        rows = po_document_rows(po, "ar")
        self.assertIn("٥ علبة", self.qty_cells(rows), rows)
        self.assertNotIn("5 boxes", self.qty_cells(rows))

    def test_the_printed_total_is_the_stored_total(self):
        po = self.order(qty=5, cost=12.5)  # 62.50
        rows = po_document_rows(po, "en")
        self.assertIn("62.50", [row[-1] for row in rows], rows)
        self.assertEqual(rows[-1][-1], "62.50")

    def test_a_multi_line_order_prints_the_total_its_lines_add_up_to(self):
        """The page goes to a supplier: a total that does not match the lines under it is a wrong order on paper."""
        r = self.c.post("/api/purchases", headers=self.admin,
                        json={"supplier_id": self.sup["id"], "branch_id": 1,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": 20, "unit_cost": 50.0},
                                        {"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 120.5},
                                        {"medicine_id": self.med_id, "quantity_ordered": 12, "unit_cost": 33.25}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            po = db.get(PurchaseOrder, r.json()["id"])
            stored = Decimal(str(po.total_amount))
            lines = sum((Decimal(str(it.quantity_ordered)) * Decimal(str(it.unit_cost)) for it in po.items), Decimal("0"))
            self.assertEqual(lines, Decimal("1519.50"))
            self.assertEqual(stored, lines, "the order is stored with a total its own lines do not add up to")
            rows = po_document_rows(po, "ar")
        finally:
            db.close()
        self.assertEqual(rows[-1][-1], "١٬٥١٩٫٥٠", rows)
        self.assertEqual(rows[-1][-1], _ar(stored, "ar"))


    def test_an_order_with_vat_prints_the_vat_and_the_total_including_it(self):
        """The supplier invoices the tax on top: a page that stops at the net total leaves it off the order.

        What the paper calls the total has to be the same number the system owes once the goods arrive
        (`po_owed_value` = received value + the tax that follows the goods), to the piastre.
        """
        from app.modules.purchasing.purchases_service import po_owed_value
        r = self.c.post("/api/purchases", headers=self.admin,
                        json={"supplier_id": self.sup["id"], "branch_id": 1, "tax_amount": 140.0,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": 20, "unit_cost": 50.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            po = db.get(PurchaseOrder, r.json()["id"])
            rows = po_document_rows(po, "en")
            labels = [row[2] for row in rows]
            self.assertIn("Subtotal (before VAT)", labels, rows)
            self.assertIn("VAT", labels, rows)
            self.assertIn("Total including VAT", labels, rows)
            self.assertEqual(rows[-1][-1], _ar(Decimal("1140.00"), "en"), rows)
            # fully received: what the paper says and what the system owes are the same number
            for it in po.items:
                it.quantity_received = it.quantity_ordered
            po.status = "received"
            db.commit()
            db.refresh(po)
            self.assertEqual(po_owed_value(po, po.items), Decimal("1140.00"))
        finally:
            db.close()

    def test_the_order_downloads_as_a_pdf(self):
        po = self.order(qty=5)
        r = self.c.get(f"/api/purchases/{po.id}/pdf", headers=self.admin, params={"lang": "ar"})
        self.assertEqual(r.status_code, 200, r.text[:400])
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        self.assertIn("attachment", r.headers["content-disposition"])

    def test_the_order_names_the_pharmacy_that_issued_it(self):
        """The order is the only document a supplier receives: an anonymous order is a page with no issuer (#2109).

        The settings hold the pharmacy's name and its tax registration; both have to reach the paper. The seam is
        `build_pdf_report`'s `extra`, which is what `shop_identity_extra` fills for the other documents.
        """
        from app.modules.purchasing import purchases_service
        from app.shared import pdf as pdf_module

        po = self.order(qty=2)
        captured = {}
        real = purchases_service.build_pdf_report

        def spy(title, subtitle, headers, rows, **kw):
            captured.update(kw)
            return real(title, subtitle, headers, rows, **kw)

        purchases_service.build_pdf_report = spy
        try:
            r = self.c.get(f"/api/purchases/{po.id}/pdf", headers=self.admin, params={"lang": "en"})
        finally:
            purchases_service.build_pdf_report = real
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        extra = captured.get("extra") or []
        text = " ".join(getattr(p, "text", "") for p in extra)
        self.assertIn("PharmaCore Care Pharmacy", text, text)
        self.assertIn("EG-774-552-901", text, text)

    def test_an_order_prints_no_empty_identity_label(self):
        """A page that says "Tax registration:" with nothing after it looks complete and is not."""
        from app.shared.pdf import shop_identity_extra
        self.assertEqual(shop_identity_extra({}, "en"), [])
        self.assertEqual(shop_identity_extra({}, "ar"), [])

    def test_an_unknown_order_is_not_found(self):
        r = self.c.get("/api/purchases/999999/pdf", headers=self.admin)
        self.assertEqual(r.status_code, 404, r.text[:200])


if __name__ == "__main__":
    unittest.main()
