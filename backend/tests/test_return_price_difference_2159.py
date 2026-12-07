"""A return states the difference between what was paid and what it handed back (#2159).

A damaged box comes back for less than the customer paid for it. Before this column the shop kept the difference and
nothing recorded it: the return said 100.00, the invoice said 114.00, and the 14.00 that stayed in the shop was
nowhere on either document.

Hand arithmetic, one taxable box on a 100.00 net at a 14% shop rate (invoice 114.00, VAT 14.00):
  * returned as it was sold: 114.00 back, difference 0.00;
  * returned for 100.00: 100.00 back, difference 14.00 (114.00 paid - 100.00 handed over), VAT inside it 12.28.

Both figures are read back from the stored row, not from the response that describes it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retdiff_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleReturn, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnPriceDifference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="DIFF-ITEM", name_ar="صنف", barcode="DF-01", purchase_price=40,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="DF-B1", quantity=500,
                                 loose_units=0, initial_quantity=500, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        self.assertAlmostEqual(float(sale["total_amount"]), 114.00, places=2)
        return sale["id"]

    def _return(self, price=None):
        item = {"medicine_id": self.med_id, "quantity": 1}
        if price is not None:
            item["unit_price"] = price
        r = self.c.post("/api/returns", headers=self.h,
                        json={"items": [item], "refund_method": "cash", "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _stored(self, return_id):
        db = SessionLocal()
        try:
            row = db.query(SaleReturn).filter(SaleReturn.id == return_id).first()
            return Decimal(str(row.price_difference or 0)), Decimal(str(row.tax_amount or 0))
        finally:
            db.close()

    def test_a_full_price_return_has_no_difference(self):
        self._sell()
        body = self._return()
        self.assertAlmostEqual(float(body["refund_amount"]), 114.00, places=2)
        difference, tax = self._stored(body["id"])
        self.assertEqual(difference, Decimal("0.00"), "the customer got back what they paid, so nothing was kept")
        self.assertEqual(tax, Decimal("14.00"))

    def test_a_return_for_less_states_what_the_shop_kept(self):
        self._sell()
        body = self._return(price=100.0)
        self.assertAlmostEqual(float(body["refund_amount"]), 100.00, places=2)
        self.assertAlmostEqual(float(body["price_difference"]), 14.00, places=2,
                               msg="the response states the difference too, so the voucher can print it")
        difference, tax = self._stored(body["id"])
        self.assertEqual(difference, Decimal("14.00"), "114.00 paid - 100.00 handed over = the 14.00 the shop kept")
        self.assertEqual(tax, Decimal("12.28"), "the VAT inside the 100.00 that went back")


if __name__ == "__main__":
    unittest.main()
