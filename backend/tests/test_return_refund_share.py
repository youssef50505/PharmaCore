"""The VAT return's taxable base is read from the invoice's lines, not from its total (#1915).

A bill of one exempt medicine at 100.00 and one taxable at 100.00, with 14% VAT, charges 14.00 and totals 214.00 -
#1683 made the sale and the receipt say so line by line. The monthly VAT report still took the taxable base from the
invoice: `total - tax`, which is 200.00 for that bill. So the month reported 200.00 of taxable sales against 14.00 of
tax - an effective 7% on a 14% sale - and it had no field in which the exempt 100.00 could be stated at all.

Hand arithmetic for the mixed bill: 100.00 taxable + 100.00 exempt = 200.00 net, tax 14.00, total 214.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatex_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 've.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}




from decimal import Decimal  # noqa: E402
from app.shared.values import D  # noqa: E402


class ReturnRefundShareTests(unittest.TestCase):
    """A return pays back the line's share of what was paid, on the invoice's own split of the discount.

    The invoice spreads its discount over the lines by net value and charges each line's VAT on what is left. A
    return split the paid total by the line's gross before that discount instead, so on a discounted bill a line
    was paid back a share the invoice never gave it: 0.59 on a 200.00 bill with a 20.00 discount (#1939).
    Measured on `0b855907` (the #1927 branch, before #1927 merges) - every number here is a pre-#1927 reading."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="RRS-TAX-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="RRS-TAX-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "RRS-B1"), (exempt, "RRS-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=200, loose_units=0,
                                     initial_quantity=200, purchase_price=40,
                                     expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _money(self, value):
        return D(value).quantize(Decimal("0.01"))

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def _line_id(self, sale_id, name_en):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
            return db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id, SaleItem.medicine_id == med_id).first()[0]
        finally:
            db.close()

    def _sell(self, items, discount, paid):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": paid, "discount_amount": discount,
            "tax_rate": 14, "items": items})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return body.get("sale", body)

    def _one_of_each(self, discount, paid):
        return self._sell([{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 1},
                           {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}], discount, paid)

    def _five_and_one(self, discount, paid):
        return self._sell([{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 5},
                           {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}], discount, paid)

    def _return_line(self, sale, name_en, quantity=1):
        line = self._line_id(sale["id"], name_en)
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": line, "quantity": quantity}], "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        return self._money(r.json()["refund_amount"])

    def test_the_exempt_line_of_a_discounted_bill_pays_back_its_own_net(self):
        """100.00 exempt less its 75.00 share of the 150.00 discount is 25.00, and the taxed line 25.00 + 3.50."""
        sale = self._one_of_each(150.0, 250)
        self.assertEqual(self._money(sale["total_amount"]), D("53.50"), "the invoice is 200.00 less 150.00 plus 3.50")
        self.assertEqual(self._return_line(sale, "EXEMPT-MED"), D("25.00"))
        other = self._one_of_each(150.0, 250)
        self.assertEqual(self._return_line(other, "TAXABLE-ITEM"), D("28.50"),
                         "25.00 of net and the 3.50 of VAT that line carried")

    def test_the_two_lines_of_a_discounted_bill_add_up_to_what_was_paid(self):
        """Nothing is created or lost: the two returns are the 53.50 the customer handed over."""
        sale = self._one_of_each(150.0, 250)
        paid = self._return_line(sale, "TAXABLE-ITEM") + self._return_line(sale, "EXEMPT-MED")
        self.assertEqual(paid, D("53.50"))

    def test_a_partial_return_of_a_five_box_line_pays_its_share(self):
        """Two boxes of the 450.00 net line are 180.00 and 25.20 of VAT: 205.20, then 307.80 for the rest."""
        sale = self._five_and_one(60.0, 700)
        self.assertEqual(self._money(sale["total_amount"]), D("603.00"), "600.00 less 60.00 plus 63.00")
        first = self._return_line(sale, "TAXABLE-ITEM", 2)
        second = self._return_line(sale, "TAXABLE-ITEM", 3)
        self.assertEqual(first, D("205.20"))
        self.assertEqual(second, D("307.80"))
        self.assertEqual(first + second, D("513.00"), "the line's whole 450.00 of net and 63.00 of VAT")

    def test_the_exempt_line_of_the_six_hundred_bill_pays_ninety(self):
        """100.00 exempt less its 10.00 share of the 60.00 discount, and no VAT on it."""
        sale = self._five_and_one(60.0, 700)
        self.assertEqual(self._return_line(sale, "EXEMPT-MED"), D("90.00"))

    def test_the_whole_taxable_line_of_the_192_60_bill_pays_back_102_60(self):
        """The issue's own repro: 200.00 less a 20.00 discount is 192.60, and the taxable line is 90.00 + 12.60."""
        sale = self._one_of_each(20.0, 200)
        self.assertEqual(self._money(sale["total_amount"]), D("192.60"))
        self.assertEqual(self._return_line(sale, "TAXABLE-ITEM"), D("102.60"),
                         "the invoice's own arithmetic puts that line's gross at 12.60 / 0.14 = 90.00 net + 12.60 VAT")
