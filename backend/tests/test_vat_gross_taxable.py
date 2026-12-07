"""The gross taxable base beside the net one, so the paper cannot be read as "net minus the refunds again" (#2267).

`taxable_sales` on the VAT return is already net of the month's returns, and `refunded_sales` sits beside it as
information. A reader who only sees those two subtracts the refund a second time and files a base smaller than the
month's. `gross_taxable_sales` is the same base before the returns, so the three rows add up on their own.

The condition this file pins: `gross_taxable_sales - refunded_sales == taxable_sales` on a month with returns, and
`gross_taxable_sales == taxable_sales` on a month without. If either fails, the field is wrong, not the screen.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_vatgross_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gross.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.models import SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _set_shop_tax_rate(rate):
    """The shop's rate is the shop's setting, not the line's: a sale may not state a rate the shop does not have."""
    db = SessionLocal()
    try:
        row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
        if row is None:
            db.add(SystemSetting(key="tax_rate", value=str(rate)))
        else:
            row.value = str(rate)
        db.commit()
    finally:
        db.close()


class VatGrossTaxable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # every month in this file holds exactly what its own case put there
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="GR-TAX", name_ar="خاضع", barcode="GR-TAX", purchase_price=100,
                           selling_price=100, min_stock=0, tax_treatment="shop", egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="GR-B", quantity=200,
                                 loose_units=0, initial_quantity=200, purchase_price=100,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cls.med_id = med.id
            db.commit()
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

    def _sell(self, month, quantity=1, rate=14):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
                "items": [{"medicine_id": self.med_id, "quantity": quantity}], "tax_rate": rate}
        r = _set_shop_tax_rate(body.get("tax_rate", 0))
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(200, r.status_code, r.text)
        sale = r.json()
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale["id"]).one()
            row.created_at = datetime(month[0], month[1], 15, 12, 0, 0)
            db.commit()
        finally:
            db.close()
        return sale["id"]

    def _report(self, month):
        r = self.c.get(f"/api/reports/vat?month={month[0]:04d}-{month[1]:02d}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_a_month_with_a_return_adds_up_gross_minus_refunds_is_the_net(self):
        sale_id = self._sell((2024, 5), quantity=2)
        db = SessionLocal()
        try:
            item_id = db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id).one()[0]
        finally:
            db.close()
        back = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "one back"})
        self.assertEqual(200, back.status_code, back.text)
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).one()
            ret.created_at = datetime(2024, 5, 16, 12, 0, 0)
            db.commit()
        finally:
            db.close()
        body = self._report((2024, 5))
        gross = float(body["gross_taxable_sales"])
        refunded = float(body["refunded_sales"])
        taxable = float(body["taxable_sales"])
        self.assertGreater(refunded, 0, body)
        self.assertAlmostEqual(taxable, round(gross - refunded, 2), places=2, msg=body)
        # the day rows carry the same figure, and they add up to it
        for d in body["days"]:
            self.assertIn("gross_taxable_sales", d)
        self.assertAlmostEqual(gross, round(sum(d["gross_taxable_sales"] for d in body["days"]), 2), places=2,
                               msg=body["days"])

    def test_a_month_without_returns_has_gross_equal_to_the_net(self):
        self._sell((2024, 6), quantity=1)
        body = self._report((2024, 6))
        self.assertEqual(0.0, float(body["refunded_sales"]), body)
        self.assertAlmostEqual(float(body["taxable_sales"]), float(body["gross_taxable_sales"]), places=2, msg=body)


if __name__ == "__main__":
    unittest.main()
