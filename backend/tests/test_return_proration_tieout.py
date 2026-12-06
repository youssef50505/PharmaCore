"""A discounted invoice returned a piece at a time gives back exactly what was paid, to the piaster.

The refund of a line is its share of the invoice total (discount and tax included), pro-rated to the tablets
coming back. Rounding each piece on its own could pay a piaster more or less than the customer handed over, so
this walks one discounted sale tablet by tablet: three partial returns must add up to the invoice total exactly,
the drawer must show the same money leaving, and the day sheet must report the same refunds. A second case
covers the same return submitted twice: the second submit is refused on quantity, and the same idempotency key
answers the first return instead of refunding again. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_returnproration_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'returnproration.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReturnProrationTieoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            # a box of two strips of five at 68.00 a box, so 6.80 a tablet, and the till can sell one tablet;
            # the price is set here because the proration arithmetic below is written for it, not for the demo's
            med.strips_per_box, med.tablets_per_strip = 2, 5
            med.selling_price = 68.0
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)
        self.shift_id = opened.json()["id"]

    def _sale(self, quantity: int, unit: str, discount: float) -> tuple[int, int, float]:
        """A cash sale of one line, paid with a large note so the change comes out of the drawer; returns
        (sale_id, sale_item_id, total_amount). The total is read from the sale, never assumed."""
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "discount_amount": discount,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": unit}],
        })
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        return body["id"], body["items"][0]["id"], body["total_amount"]

    def _return_one(self, sale_id: int, item_id: int, unit: str = "tablet", key: str = ""):
        payload = {"items": [{"sale_item_id": item_id, "quantity": 1, "unit": unit}], "reason": "customer brought it back"}
        if key:
            payload["idempotency_key"] = key
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json=payload)

    def _return_piece(self, sale_id: int, item_id: int, quantity: int, unit: str):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": item_id, "quantity": quantity, "unit": unit}], "reason": "part of the box back"})

    def _return_two(self, sale_id: int, item_id: int, key: str = ""):
        payload = {"items": [{"sale_item_id": item_id, "quantity": 2, "unit": "tablet"}], "reason": "two back"}
        if key:
            payload["idempotency_key"] = key
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json=payload)

    def _shift_refunds_cash(self) -> float:
        """What the open drawer has paid back so far: the same figure the cashier sees on the till screen."""
        body = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()
        return body["shift"]["figures"]["cash_refunds"]

    def _day_returns(self, day: str) -> dict:
        r = self.c.get(f"/api/finance/daily-closing?day={day}&branch_id=1", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        return r.json()["returns"]

    def test_a_discounted_sale_returned_tablet_by_tablet_adds_up_to_what_was_paid(self):
        sale_id, item_id, total = self._sale(3, "tablet", 0.01)
        self.assertAlmostEqual(total, 20.39, places=2, msg="three tablets at 6.80 less one piaster")

        first = self._return_one(sale_id, item_id)
        self.assertEqual(200, first.status_code, first.text)
        second = self._return_one(sale_id, item_id)
        self.assertEqual(200, second.status_code, second.text)
        third = self._return_one(sale_id, item_id)
        self.assertEqual(200, third.status_code, third.text)

        pieces = [first.json()["refund_amount"], second.json()["refund_amount"], third.json()["refund_amount"]]
        self.assertAlmostEqual(sum(pieces), total, places=2,
                               msg=f"the three returns must give back exactly the invoice total, got {pieces}")
        self.assertAlmostEqual(self._shift_refunds_cash(), total, places=2,
                               msg="the drawer pays out exactly what the invoice took in")

        day = self._day_returns(__import__("app.core.clock", fromlist=["clock"]).today().isoformat())
        self.assertAlmostEqual(day["total"], total, places=2)
        self.assertAlmostEqual(day["cash"], total, places=2)

    def test_the_same_return_twice_is_refused_on_quantity_and_answered_once_under_one_key(self):
        sale_id, item_id, total = self._sale(3, "tablet", 0.0)

        first = self._return_two(sale_id, item_id, key="ret-key-1")
        self.assertEqual(200, first.status_code, first.text)
        again = self._return_two(sale_id, item_id, key="ret-key-1")
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"], "a retried submit answers the return already written")
        db = SessionLocal()
        try:
            self.assertEqual(1, db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).count(),
                             "one key never refunds twice")
        finally:
            db.close()

        # only one tablet is left on the invoice, so two more is refused rather than refunded
        beyond = self._return_two(sale_id, item_id)
        self.assertEqual(400, beyond.status_code, beyond.text)
        self.assertEqual("return_quantity_exceeds", beyond.json().get("code"))

        last = self._return_one(sale_id, item_id)
        self.assertEqual(200, last.status_code, last.text)
        self.assertAlmostEqual(self._shift_refunds_cash(), total, places=2,
                               msg="three tablets back, the invoice total out, never a fourth refund")
        after = self._return_one(sale_id, item_id)
        self.assertEqual(400, after.status_code, after.text)
        self.assertEqual("sale_not_completed", after.json().get("code"),
                         "a fully refunded invoice takes no further return")


    def test_a_box_sold_with_a_discount_comes_back_as_strips_and_tablets_to_the_piaster(self):
        sale_id, item_id, total = self._sale(1, "box", 0.01)
        self.assertAlmostEqual(total, 67.99, places=2, msg="one box at 68.00 less one piaster")

        strip = self._return_piece(sale_id, item_id, 1, "strip")
        self.assertEqual(200, strip.status_code, strip.text)
        rest = self._return_piece(sale_id, item_id, 5, "tablet")
        self.assertEqual(200, rest.status_code, rest.text)

        pieces = [strip.json()["refund_amount"], rest.json()["refund_amount"]]
        self.assertAlmostEqual(sum(pieces), total, places=2,
                               msg=f"half a box then the other half gives back the whole invoice, got {pieces}")
        self.assertAlmostEqual(self._shift_refunds_cash(), total, places=2)


if __name__ == "__main__":
    unittest.main()
