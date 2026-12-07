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
from app.models import Sale  # noqa: E402
from app.modules.finance.einvoice_queue import _full_refund_rows  # noqa: E402
from app.shared.values import D, money_round, paid_by_line  # noqa: E402


class EtaCreditNoteRowsTests(unittest.TestCase):
    """The ETA credit note for a whole-invoice refund declares each line what the invoice charged it.

    `_full_refund_rows` split the sale's total over the items by `line_total`, the value before the invoice
    discount, so a mixed basket put half the invoice's VAT on the exempt line: 96.30 for a line sold at 90.00, and
    96.30 for a line the invoice charged 102.60. It now reads `paid_by_line`, the same split the refund path uses,
    so the two cannot disagree - and when #1939 corrects that split the document follows it with no change here.
    Measured on `edb7b0ad` (main, before #1927 and #1939): the exempt line was declared at 107% of its value."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            plain = Medicine(name_en="TAXABLE-ITEM", name_ar="صنف خاضع", barcode="ECN-01",
                             purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            exempt = Medicine(name_en="EXEMPT-MED", name_ar="دواء معفى", barcode="ECN-02",
                              purchase_price=40, selling_price=100, min_stock=0, egs_tax_code="EG-100001-01",
                              tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add_all([plain, exempt])
            db.flush()
            for med, lot in ((plain, "ECN-B1"), (exempt, "ECN-B2")):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=lot, quantity=100, loose_units=0,
                                     initial_quantity=100, purchase_price=40,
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
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _med_id(self, name_en):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == name_en).first()[0]
        finally:
            db.close()

    def _rows_and_split(self):
        """(the credit note's row amounts, the sale total, the invoice's own per-line split) for a discounted bill."""
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 10000, "discount_amount": 20.0,
            "items": [{"medicine_id": self._med_id("TAXABLE-ITEM"), "quantity": 1},
                      {"medicine_id": self._med_id("EXEMPT-MED"), "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        db = SessionLocal()
        try:
            obj = db.query(Sale).filter(Sale.id == sale["id"]).first()
            rows = _full_refund_rows(obj)
            shares = paid_by_line(obj)
            return ([D(row.amount) for row in rows], D(sale["total_amount"]),
                    [money_round(shares[it.id]) for it in obj.items])
        finally:
            db.close()

    def test_each_row_is_what_the_invoice_charged_that_line(self):
        """The rows read the invoice's own split, not the line values before the discount."""
        amounts, total, split = self._rows_and_split()
        self.assertEqual(total, D("192.60"), "200.00 less the 20.00 discount plus 12.60 of VAT")
        self.assertEqual(amounts, split,
                         "the credit note declares the same per-line amounts the refund path pays")

    def test_the_rows_add_up_to_what_the_customer_paid(self):
        """A credit note that does not add up to the invoice is not a credit note."""
        amounts, total, _split = self._rows_and_split()
        self.assertEqual(sum(amounts, Decimal("0")), total)
