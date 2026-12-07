"""A refund in one month may not rewrite the VAT of another (#2202).

A November invoice stays November: refunding it in December leaves the November return at 200.00 + 28.00 in **both**
reports, and the reversal is booked on the day the drawer paid it back. Before this, the monthly report kept the sale
while the treatment book dropped it, so one database printed two Novembers - 200.00 in one, 0.00 in the other.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refundmonth_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, Shift, ShiftMember, StockMovement, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SOLD_IN = datetime(2025, 11, 15, 12, 0, 0)


class RefundKeepsTheSaleMonth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="RM-TAX", name_ar="خاضع", barcode="RM-TAX", purchase_price=50,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RM-B", quantity=50, loose_units=0,
                                 initial_quantity=50, purchase_price=50,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"   # stated here, not inherited: the invoice this file is about carries 28.00 of VAT
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell_in_november(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 228.0,
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale["id"]).one()
            row.created_at = SOLD_IN
            db.commit()
        finally:
            db.close()
        return sale["id"]

    def _monthly(self, month):
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _book(self, month):
        r = self.c.get(f"/api/reports/vat-by-treatment?date_from={month}-01&date_to={month}-28", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_december_refund_leaves_november_alone_in_both_reports(self):
        sale_id = self._sell_in_november()
        nov_before, book_before = self._monthly("2025-11"), self._book("2025-11")
        self.assertAlmostEqual(float(nov_before["taxable_sales"]), 200.00, places=2, msg=nov_before)
        self.assertAlmostEqual(float(nov_before["net_tax_due"]), 28.00, places=2, msg=nov_before)
        self.assertAlmostEqual(float(book_before["taxable_turnover"]), 200.00, places=2, msg=book_before)

        this_month = clock.today().isoformat()[:7]
        refund_month_before = self._monthly(this_month)
        book_refund_month_before = self._book(this_month)

        refunded = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h, json={"reason": "customer changed mind"})
        self.assertEqual(refunded.status_code, 200, refunded.text)

        nov_after, book_after = self._monthly("2025-11"), self._book("2025-11")
        self.assertAlmostEqual(float(nov_after["taxable_sales"]), 200.00, places=2,
                               msg=f"November's turnover moved after a {this_month} refund: {nov_after}")
        self.assertAlmostEqual(float(nov_after["net_tax_due"]), 28.00, places=2,
                               msg=f"November's VAT moved after a {this_month} refund: {nov_after}")
        self.assertAlmostEqual(float(book_after["taxable_turnover"]), 200.00, places=2,
                               msg=f"the treatment book lost November after a {this_month} refund: {book_after}")

        refund_month_after = self._monthly(this_month)
        book_refund_month_after = self._book(this_month)
        self.assertAlmostEqual(float(refund_month_after["net_tax_due"]) - float(refund_month_before["net_tax_due"]),
                               -28.00, places=2, msg=f"the refund month must carry the reversal: {refund_month_after}")
        self.assertAlmostEqual(float(book_refund_month_after["taxable_turnover"])
                               - float(book_refund_month_before["taxable_turnover"]), -200.00, places=2,
                               msg=f"the treatment book must carry the reversal too: {book_refund_month_after}")

    def test_a_refund_with_no_movement_has_a_known_day_or_is_counted(self):
        """A refund's day comes from the invoice itself; when nothing says which day it was, the book counts it.

        Dating it by the sale day was the fallback #2154 removed - it rewrote a closed month."""
        month = clock.today().isoformat()[:7]
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 228.0,
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale_id = r.json()["id"]
        refunded = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h, json={"reason": "returned"})
        self.assertEqual(refunded.status_code, 200, refunded.text)
        # the drawer paid it back, so the refund has a movement and a day of its own: nothing to report
        self.assertNotIn("refunds_without_stock_movement", self._book(month))

        # the same invoice with the movement taken away still has its own day (`Sale.refunded_at`, written by the
        # refund itself), so it is dated and nothing is unknown: the counter must stay quiet (#2154)
        db = SessionLocal()
        try:
            gone = (db.query(StockMovement)
                    .filter(StockMovement.reference_type == "REFUND", StockMovement.reference_id == sale_id)
                    .delete())
            self.assertGreaterEqual(gone, 1, "the refund flow wrote no REFUND movement to remove")
            db.commit()
            self.assertIsNotNone(db.get(Sale, sale_id).refunded_at, "the refund did not write the day it happened")
        finally:
            db.close()
        self.assertNotIn("refunds_without_stock_movement", self._book(month))

        # an invoice marked refunded with neither a movement nor a date - an imported row, or one written before
        # either existed. Nothing says which day the money went back, so the book counts it instead of dating it.
        db = SessionLocal()
        try:
            db.execute(update(Sale).where(Sale.id == sale_id).values(refunded_at=None))
            db.commit()
        finally:
            db.close()
        book = self._book(month)
        self.assertEqual(book.get("refunds_without_stock_movement"), 1, book)


if __name__ == "__main__":
    unittest.main()
