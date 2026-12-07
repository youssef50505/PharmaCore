"""A return entered without the invoice hands back the customer's price, VAT inside it, never more (#2159).

Two rules, and the two used to disagree:
  * the shelf price is the customer's price with the VAT inside it - grossing it up again by the sale line's VAT
    paid 129.96 for a 114.00 box;
  * the sale line is the ceiling: a pack whose price went up after the sale cannot hand back more than the customer
    paid for it.

Hand arithmetic, one taxable box sold at a 100.00 net on a 14% shop rate (invoice 114.00, VAT 14.00):
  * returned as it was sold: 114.00 back, 14.00 of it VAT;
  * the catalogue price raised to 150.00 after the sale: still 114.00, not 171.00;
  * a pharmacist types 100.00 (a damaged box): 100.00 back, 12.28 of it VAT.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retgross_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StandaloneReturnPrice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="GROSS-ITEM", name_ar="صنف", barcode="GR-01", purchase_price=40,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                           tax_treatment="shop", tax_reason_code="shop_default")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="GR-B1", quantity=500,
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
        return sale["id"], sale["items"][0]["id"]

    def _return(self, price=None):
        item = {"medicine_id": self.med_id, "quantity": 1}
        if price is not None:
            item["unit_price"] = price
        r = self.c.post("/api/returns", headers=self.h,
                        json={"items": [item], "refund_method": "cash", "reason": "returned"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _set_shelf(self, price):
        db = SessionLocal()
        try:
            db.query(Medicine).filter(Medicine.id == self.med_id).update({"selling_price": price})
            db.commit()
        finally:
            db.close()

    def test_the_shelf_price_comes_back_with_its_vat_inside_it(self):
        self._sell()
        body = self._return()
        self.assertAlmostEqual(float(body["refund_amount"]), 114.00, places=2,
                               msg="the price the customer paid, not that price grossed up again")
        self.assertAlmostEqual(float(body["tax_amount"]), 14.00, places=2)

    def test_the_sale_line_is_the_ceiling_when_the_return_names_the_sale(self):
        sale_id, item_id = self._sell()
        self._set_shelf(150)
        try:
            r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
                "items": [{"sale_item_id": item_id, "quantity": 1}],
                "refund_method": "cash", "reason": "returned"})
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertAlmostEqual(float(body["refund_amount"]), 114.00, places=2,
                                   msg="a pack priced up after the sale cannot hand back more than was paid for it")
            self.assertAlmostEqual(float(body["tax_amount"]), 14.00, places=2)
        finally:
            self._set_shelf(100)

    def test_a_walk_in_return_pays_the_sale_line_and_the_branch_still_caps_it(self):
        # Two ceilings exist and they are not the same one. The sale-line price is where the money comes from: a
        # return with no invoice names no sale, so it is priced off the oldest open sale line, what that box actually
        # took from the customer - not today's shelf, which after a price rise would hand back more than came in
        # (#2089, #2223). The ceiling that protects the money is the branch's: what is still returnable out of what
        # this branch sold, so the second box that was never sold is refused.
        self._sell()
        self._set_shelf(150)
        try:
            r = self.c.post("/api/returns", headers=self.h, json={
                "items": [{"medicine_id": self.med_id, "quantity": 1}],
                "refund_method": "cash", "reason": "brought back"})
            self.assertEqual(200, r.status_code, r.text)
            self.assertAlmostEqual(float(r.json()["refund_amount"]), 114.00, places=2)  # not today's 171.00
            again = self.c.post("/api/returns", headers=self.h, json={
                "items": [{"medicine_id": self.med_id, "quantity": 1}],
                "refund_method": "cash", "reason": "brought back"})
            self.assertEqual(409, again.status_code, again.text)
            self.assertEqual("return_quantity_exceeds_sales", again.json()["code"])
        finally:
            self._set_shelf(100)

    def test_a_typed_price_stands(self):
        self._sell()
        body = self._return(price=100.0)
        self.assertAlmostEqual(float(body["refund_amount"]), 100.00, places=2)
        self.assertAlmostEqual(float(body["tax_amount"]), 12.28, places=2)


if __name__ == "__main__":
    unittest.main()
