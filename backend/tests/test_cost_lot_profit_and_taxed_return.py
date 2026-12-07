"""A sale that spans two cost lots, and a taxed invoice with a discount: the profit and the refund
must follow the money that actually moved.

The till prices a sale from the medicine's selling price, but the cost of a box is the purchase price
of the lot FEFO actually took it from. A shop that buys the same medicine twice at different prices
(a 10.00 lot and a 16.00 lot) earns less on the boxes that come off the dear lot, and a return has to
give the customer back the share of the invoice they paid - discount and tax included - and put the
boxes back on the shelf in the lot they came from.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lotprofit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lotprofit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CostLotProfitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # a fresh pair of lots per test: a test that sells 12 boxes empties the cheap lot
            cls.lots = cls._medicine(db, "Lot Med", "دواء الدفعتين", "LOT-1", 25.0, [(10, 10.0, 200), (10, 16.0, 500)])
            cls.lots2 = cls._medicine(db, "Lot Med 2", "دواء الدفعتين ٢", "LOT-2", 25.0, [(10, 10.0, 200), (10, 16.0, 500)])
            cls.taxed = cls._medicine(db, "Tax Med", "دواء الضريبة", "TAX-1", 100.0, [(20, 60.0, 300)])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @staticmethod
    def _medicine(db, en, ar, barcode, price, lots):
        # this file measures VAT on purpose, so its items are taxable: a medicine is exempt by default now
        med = Medicine(name_en=en, name_ar=ar, barcode=barcode, purchase_price=lots[0][1], selling_price=price,
                       min_stock=0, tax_treatment="shop", tax_reason_code="shop_default")
        db.add(med)
        db.flush()
        for i, (qty, cost, days) in enumerate(lots):
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"L{i + 1}", quantity=qty, purchase_price=cost,
                                 selling_price=price, expiry_date=clock.today() + timedelta(days=days), status="active"))
        return med.id

    def set_tax(self, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = str(rate)
            else:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            db.commit()
        finally:
            db.close()

    def summary(self):
        today = clock.today()
        r = self.c.get(f"/api/reports/analytics?date_from={today - timedelta(days=30)}&date_to={today}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["summary"]

    def stock(self, medicine_id):
        r = self.c.get("/api/inventory/overview?branch_id=1", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return {b["batch_number"]: b["quantity"] for b in r.json()["batches"] if b["medicine_id"] == medicine_id}

    def test_a_sale_spanning_two_lots_costs_the_lots_it_took(self):
        self.set_tax(14)
        before = self.summary()
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.lots, "quantity": 12}], "payment_method": "cash", "amount_paid": 1000})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertAlmostEqual(sale["total_amount"], 342.0, places=2)  # 300.00 of goods at the shop rate
        self.assertEqual(self.stock(self.lots), {"L1": 0, "L2": 8}, "FEFO empties the cheap lot first")
        self.assertAlmostEqual(self.summary()["total_sales"] - before["total_sales"], 342.0, places=2)
        # 10 boxes at 10.00 + 2 at 16.00 = 132.00 of goods, so 300 - 132 = 168, not the 180 a
        # medicine-level purchase price would have claimed
        self.assertAlmostEqual(self.summary()["total_profit"] - before["total_profit"], 168.0, places=2)

    def test_a_return_goes_back_to_its_own_lot_and_gives_back_its_cost(self):
        self.set_tax(14)
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.lots2, "quantity": 12}], "payment_method": "cash", "amount_paid": 1000})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        dear = [it for it in sale["items"] if round(float(it["unit_cost"]), 2) == 16.0]
        self.assertEqual(len(dear), 1, sale["items"])
        before = self.summary()
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": dear[0]["id"], "quantity": 2}], "reason": "مرتجع"})
        self.assertEqual(ret.status_code, 200, ret.text)
        self.assertAlmostEqual(ret.json()["refund_amount"], 57.0, places=2)  # 50.00 of goods plus its VAT
        self.assertEqual(self.stock(self.lots2), {"L1": 0, "L2": 10}, "the boxes go back into the lot they were sold from")
        after = self.summary()
        self.assertAlmostEqual(after["total_sales"] - before["total_sales"], -57.0, places=2)
        self.assertAlmostEqual(after["total_profit"] - before["total_profit"], -18.0, places=2)

    def test_a_taxed_discounted_return_gives_back_the_share_the_customer_paid(self):
        self.set_tax(14)
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.taxed, "quantity": 3}], "payment_method": "cash",
            "amount_paid": 307.80, "discount_amount": 30})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertAlmostEqual(sale["total_amount"], 307.80, places=2)
        self.assertAlmostEqual(sale["tax_amount"], 37.80, places=2)
        before = self.summary()
        ret = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                          json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "مرتجع"})
        self.assertEqual(ret.status_code, 200, ret.text)
        # a third of the invoice as the customer paid it: 300 - 30 discount = 270, +14% tax = 307.80
        self.assertAlmostEqual(ret.json()["refund_amount"], 102.60, places=2)
        self.assertAlmostEqual(self.summary()["total_sales"] - before["total_sales"], -102.60, places=2)
        self.set_tax(0)


if __name__ == "__main__":
    unittest.main()
