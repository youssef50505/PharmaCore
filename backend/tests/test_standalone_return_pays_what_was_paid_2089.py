"""A return without an invoice pays what the customer paid, not the catalogue price (#2089, #2223).

The return priced its refund from `med.selling_price` - the shelf today - while the allowance it is measured against
is the money that actually came in. On a discounted sale the two disagree, and the difference is real cash:

  * sold at a discount and nothing else ever sold: the catalogue price is bigger than what came in, so the return is
    refused 409 and the customer cannot bring back a box bought in this branch;
  * a full-price sale earlier in the branch: the return goes through and hands back the catalogue price, which is more
    than the customer paid, and the difference leaves the drawer with no invoice and no sale behind it.

Hand arithmetic, one taxable box, net 100.00 on a 14% shop rate, so the customer's price is 114.00:

  * sold with an 11.40 discount: 102.60 came in, so 102.60 goes back;
  * sold once at 114.00 and once at 102.60: the returns consume the lines oldest first, 114.00 then 102.60, and the
    drawer gives back exactly the 216.60 that came in - never the catalogue's 228.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retpaid_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StandaloneReturnPaysWhatWasPaid(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="PAID-ITEM", name_ar="صنف", barcode="PAID-01", purchase_price=40,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PAID-B1", quantity=500,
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
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 1000})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell_full(self, discount: float = 0.0) -> tuple[int, int, float]:
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "discount_amount": discount,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        return int(sale["id"]), int(sale["items"][0]["id"]), float(sale["total_amount"])

    def _sell(self, discount: float = 0.0) -> float:
        return self._sell_full(discount)[2]

    def _cash(self) -> float:
        figures = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]
        return float(figures["expected_cash"])

    def _return(self):
        return self.c.post("/api/returns", headers=self.h,
                           json={"items": [{"medicine_id": self.med_id, "quantity": 1}],
                                 "refund_method": "cash", "reason": "returned without the invoice"})

    def test_a_discounted_sale_can_be_returned_and_pays_the_discounted_price(self):
        paid = self._sell(discount=10.00)  # 100.00 less 10.00 = 90.00 net, 102.60 with the 14% VAT inside
        self.assertAlmostEqual(paid, 102.60, places=2)
        r = self._return()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(r.json()["refund_amount"]), 102.60, places=2)

    def test_two_sales_are_returned_oldest_first_and_the_drawer_gives_back_what_came_in(self):
        self.assertAlmostEqual(self._sell(), 114.00, places=2)              # the older line
        self.assertAlmostEqual(self._sell(discount=10.00), 102.60, places=2)  # the newer one
        first = self._return()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertAlmostEqual(float(first.json()["refund_amount"]), 114.00, places=2)
        second = self._return()
        self.assertEqual(second.status_code, 200, second.text)
        self.assertAlmostEqual(float(second.json()["refund_amount"]), 102.60, places=2)

    def test_a_full_price_sale_still_returns_the_full_price(self):
        paid = self._sell()
        self.assertAlmostEqual(paid, 114.00, places=2)
        r = self._return()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(r.json()["refund_amount"]), 114.00, places=2)

    def test_a_box_returned_on_its_invoice_does_not_strand_the_box_behind_it(self):
        # QC on 37a9ef37: two boxes in the branch, the 114.00 one came back on its invoice, and the 102.60 box behind
        # it was refused 409 "a refund of 114.00 exceeds the 102.60 still returnable" - the queue had already dropped
        # the refunded line but still counted that return against the line that was left.
        sale_id, sale_item_id, paid = self._sell_full()                    # the older line, 114.00
        self.assertAlmostEqual(paid, 114.00, places=2)
        self.assertAlmostEqual(self._sell(discount=10.00), 102.60, places=2)
        on_invoice = self.c.post("/api/returns", headers=self.h, json={
            "sale_id": sale_id, "refund_method": "cash", "reason": "returned with the invoice",
            "items": [{"sale_item_id": sale_item_id, "medicine_id": self.med_id, "quantity": 1,
                       "unit": "box"}]})
        self.assertEqual(200, on_invoice.status_code, on_invoice.text)
        self.assertAlmostEqual(float(on_invoice.json()["refund_amount"]), 114.00, places=2)
        without = self._return()
        self.assertEqual(200, without.status_code, without.text)           # 409 on 37a9ef37
        self.assertAlmostEqual(float(without.json()["refund_amount"]), 102.60, places=2)
        self.assertAlmostEqual(self._cash(), 1000.00, places=2)            # both boxes back: the drawer is where it began


if __name__ == "__main__":
    unittest.main()
