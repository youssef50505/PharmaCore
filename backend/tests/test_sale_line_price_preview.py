"""The till must show the price the server will post (#1412, option A).

Under pricing_policy=batch_price the shop charges the batch's own selling price, so a till that shows the
catalogue price and sends it is refused with price_changed and the medicine cannot be sold at all. The server
now answers the question itself: GET /api/sales/line-price returns the exact unit price for the line, and a sale
sent with that price posts without a refusal.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lineprice_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lineprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


_SEQ = [0]


def _next_id() -> int:
    """A counter, not `hash(name)`: Python randomises string hashing per process, so two names could share a number
    and the test would fail for a reason nobody can reproduce (#2586)."""
    _SEQ[0] += 1
    return _SEQ[0]



class LinePricePreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        opened = cls.client.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0.0}, headers=cls.h)
        assert opened.status_code in (200, 201), opened.text
        # Deliberate: this file measures the price the preview quotes against the price the server charges.
        # The rate is pinned to zero here instead of inherited from the seed, so no VAT sits between the two.
        pinned = cls.client.put("/api/settings", json={"settings": {"tax_rate": "0"}}, headers=cls.h)
        assert pinned.status_code == 200, pinned.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def policy(self, value):
        r = self.client.put("/api/settings", json={"settings": {"pricing_policy": value}}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    def medicine(self, name, box_price, batches):
        """A medicine whose batches carry their own selling prices."""
        r = self.client.post(
            "/api/medicines",
            json={
                "name_en": name, "name_ar": name, "selling_price": box_price, "purchase_price": 10,
                "barcode": str(9_000_000_000 + _next_id()),
                "strips_per_box": 1, "tablets_per_strip": 1, "min_stock": 0, "requires_prescription": False,
                "branch_id": 1, "quantity": 0,
            },
            headers=self.h,
        )
        self.assertEqual(r.status_code, 200, r.text)
        med = r.json()
        for number, price, qty in batches:
            rb = self.client.post(
                "/api/medicines/batches",
                json={"medicine_id": med["id"], "branch_id": 1, "batch_number": number,
                      "quantity": qty, "purchase_price": 10, "selling_price": price,
                      "expiry_date": "2028-06-30"},
                headers=self.h,
            )
            self.assertEqual(rb.status_code, 200, rb.text)
        return med["id"]

    def preview(self, med_id, quantity, unit="box"):
        r = self.client.get(
            f"/api/sales/line-price?medicine_id={med_id}&branch_id=1&quantity={quantity}&unit={unit}",
            headers=self.h,
        )
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sell(self, med_id, quantity, unit_price):
        return self.client.post(
            "/api/sales",
            json={
                "branch_id": 1, "payment_method": "cash",
                "items": [{"medicine_id": med_id, "quantity": quantity, "unit": "box", "unit_price": unit_price}],
                "amount_paid": 5000.0,
            },
            headers=self.h,
        )

    def test_batch_price_shop_can_sell_at_the_price_it_shows(self):
        """Before: the till sent the catalogue 25.00 while the shop charges the batch's 30.00, so every attempt
        was refused with price_changed and the medicine could not be sold. Now the server answers with 30.00 and
        the sale posts."""
        med_id = self.medicine("Batch Priced Med", 25.0, [("BP-1", 30.0, 50)])
        self.policy("batch_price")
        try:
            shown = self.preview(med_id, 1)
            self.assertEqual(shown["unit_price"], 30.0)
            self.assertEqual(shown["line_total"], 30.0)
            self.assertEqual(shown["pricing_policy"], "batch_price")

            r = self.sell(med_id, 1, shown["unit_price"])
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["total_amount"], 30.0)

            # the catalogue price is still what the shelf says, and sending it is still refused, naming the batch price
            self.assertEqual(self.preview(med_id, 1)["unit_price"], 30.0)
            refused = self.sell(med_id, 1, 25.0)
            self.assertEqual(refused.status_code, 409, refused.text)
            self.assertIn("سعر التشغيلة", refused.text)
        finally:
            self.policy("default_price")

    def test_mixed_batches_quote_the_average_the_server_charges(self):
        """Two batches at different prices: 10 @ 60 then 2 @ 68 is 736 for 12, so the line price is 61.33 and a
        sale sent at 61.33 posts without a refusal."""
        med_id = self.medicine("Two Price Med", 60.0, [("TP-OLD", 60.0, 10), ("TP-NEW", 68.0, 10)])
        self.policy("batch_price")
        try:
            shown = self.preview(med_id, 12)
            self.assertEqual(shown["line_total"], 736.0)
            self.assertEqual(shown["unit_price"], 61.33)

            r = self.sell(med_id, 12, shown["unit_price"])
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["total_amount"], 736.0)
        finally:
            self.policy("default_price")

    def test_default_price_shop_quotes_the_catalogue_price(self):
        med_id = self.medicine("Default Priced Med", 25.0, [("DP-1", 30.0, 50)])
        shown = self.preview(med_id, 2)
        self.assertEqual(shown["unit_price"], 25.0)
        self.assertEqual(shown["line_total"], 50.0)
        self.assertEqual(self.sell(med_id, 2, shown["unit_price"]).status_code, 200)

    def test_a_line_beyond_stock_is_refused_with_the_stock_reason(self):
        med_id = self.medicine("Short Med", 10.0, [("SH-1", 10.0, 3)])
        r = self.client.get(
            f"/api/sales/line-price?medicine_id={med_id}&branch_id=1&quantity=9&unit=box", headers=self.h
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "quantity_invalid")


if __name__ == "__main__":
    unittest.main()
