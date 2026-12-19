"""A return pays back what the customer paid, not what the medicine costs today.

The till prices a line from the catalogue at the moment of the sale, and the refund is the line's share of that
invoice total. A price change between the sale and the return must therefore leave the refund alone: the shop
gives back the money it took. The same walk covers the exchange a counter actually performs - the return plus a
new sale at the new price - and the drawer must net to the difference, not to the old price twice. Isolated
temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pricechange_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pricechange.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReturnAfterPriceChangeTests(unittest.TestCase):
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
            med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def _sale(self, quantity: int, unit: str, paid: float = 1000) -> tuple[int, int, float]:
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": paid,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": unit}],
        })
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        return body["id"], body["items"][0]["id"], body["total_amount"]

    def _reprice(self, selling_price: float, approved: bool = False) -> None:
        body = {"selling_price": selling_price}
        if approved:  # the move is past the limit: only the test that means it asks for the approval
            body["allow_large_price_change"] = True
        r = self.c.put(f"/api/medicines/{self.med_id}", headers=self.h, json=body)
        self.assertEqual(200, r.status_code, r.text)

    def _figures(self) -> dict:
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]

    def _return(self, sale_id: int, item_id: int, quantity: int, unit: str = "tablet"):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": item_id, "quantity": quantity, "unit": unit}], "reason": "back after the price moved"})

    def test_a_price_rise_between_the_sale_and_the_return_does_not_change_the_refund(self):
        sale_id, item_id, total = self._sale(3, "tablet")
        self.assertAlmostEqual(total, 20.40, places=2, msg="three tablets at 6.80")

        self._reprice(100.00, approved=True)  # a box of ten is now 100.00, so a tablet is 10.00

        back = self._return(sale_id, item_id, 1)
        self.assertEqual(200, back.status_code, back.text)
        self.assertAlmostEqual(back.json()["refund_amount"], 6.80, places=2,
                               msg="the customer gets back what they paid, not today's price")
        self.assertAlmostEqual(self._figures()["cash_refunds"], 6.80, places=2)

        rest = self._return(sale_id, item_id, 2)
        self.assertEqual(200, rest.status_code, rest.text)
        self.assertAlmostEqual(back.json()["refund_amount"] + rest.json()["refund_amount"], 20.40, places=2,
                               msg="the whole invoice comes back at the old price")

    def test_an_exchange_is_a_return_at_the_old_price_and_a_sale_at_the_new_one(self):
        sale_id, item_id, total = self._sale(3, "tablet")
        self.assertAlmostEqual(total, 20.40, places=2)
        self._reprice(100.00, approved=True)  # a tablet is now 10.00

        back = self._return(sale_id, item_id, 3)
        self.assertEqual(200, back.status_code, back.text)
        self.assertAlmostEqual(back.json()["refund_amount"], 20.40, places=2, msg="the old three come back whole")

        exchanged_sale, _, new_total = self._sale(2, "tablet")
        self.assertAlmostEqual(new_total, 20.00, places=2, msg="two tablets at today's 10.00")
        self.assertNotEqual(sale_id, exchanged_sale)

        figures = self._figures()
        self.assertAlmostEqual(figures["cash_refunds"], 20.40, places=2)
        self.assertAlmostEqual(figures["cash_sales"], 40.40, places=2,
                               msg="both invoices took cash: 20.40 for the first, 20.00 for the exchange")
        self.assertAlmostEqual(figures["expected_cash"], 1020.00, places=2,
                               msg="1000 opening + 40.40 in - 20.40 back out = 1020.00, so the exchange nets 20.00")


if __name__ == "__main__":
    unittest.main()
