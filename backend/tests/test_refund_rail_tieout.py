"""A refund goes back on the rail the money came in on, and only a return without an invoice picks a rail.

A card sale returned must not pay cash out of the drawer: the till would lose the cash and the card would keep
the money. The sale return therefore takes its rail from the invoice, and the drawer's cash figure stays put; a
stand-alone return (no invoice behind it) may name a rail, and only then does cash leave the drawer. This walks
both, plus the attempt to name a rail on a sale return, which the API has no field for and so cannot honour.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refundrail_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refundrail.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class RefundRailTests(unittest.TestCase):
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
            # a branch that has sold the medicine prices an invoice-less return off that sale (#2089), and this
            # file walks the rails, not the price: clear the seed's demo sales so the shelf price is the one used
            db.query(SaleReturnItem).delete()
            db.query(SaleReturn).delete()
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})["admin"]
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def _sale(self, method: str, paid: float = 1000) -> tuple[int, int, float]:
        # only cash may be handed back as change, so a card sale pays its bill exactly; the 1000.00 overpay is the
        # cash case's, where change is the point
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": method, "amount_paid": paid,
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "tablet"}],
        })
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        return body["id"], body["items"][0]["id"], body["total_amount"]

    def _figures(self) -> dict:
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]

    def _day(self) -> dict:
        return self.c.get("/api/finance/daily-closing?branch_id=1", headers=self.h).json()

    def test_a_card_sale_returns_on_the_card_and_takes_no_cash_from_the_drawer(self):
        sale_id, item_id, total = self._sale("card", paid=13.60)
        self.assertAlmostEqual(total, 13.60, places=2)

        back = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": item_id, "quantity": 2, "unit": "tablet"}], "reason": "wrong strength"})
        self.assertEqual(200, back.status_code, back.text)
        self.assertEqual("card", back.json()["refund_method"], "the money goes back where it came from")
        self.assertAlmostEqual(back.json()["refund_amount"], total, places=2)

        figures = self._figures()
        self.assertAlmostEqual(figures["cash_refunds"], 0.00, places=2,
                               msg="no cash leaves the drawer for a card refund")
        self.assertAlmostEqual(figures["expected_cash"], 1000.00, places=2)
        day = self._day()
        rails = {row["method"]: row["amount"] for row in day["returns"]["by_method"]}
        self.assertAlmostEqual(rails.get("card", 0), total, places=2)
        self.assertAlmostEqual(rails.get("cash", 0), 0.00, places=2)

    def test_a_sale_return_cannot_name_a_different_rail(self):
        sale_id, item_id, total = self._sale("card", paid=13.60)
        back = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": item_id, "quantity": 1, "unit": "tablet"}],
            "refund_method": "cash", "reason": "asked for cash instead"})
        # before this change the request answered 200 and the server silently substituted the invoice's rail, so a
        # cashier who asked for cash got a card refund and no word about it; now it is refused and says which rail
        # the invoice goes back on
        self.assertEqual(400, back.status_code, back.text)
        self.assertEqual("return_method_not_honoured", back.json()["code"])
        self.assertAlmostEqual(self._figures()["cash_refunds"], 0.00, places=2,
                               msg="a refused return refunds nothing")

    def test_a_return_without_an_invoice_may_name_cash_and_then_it_leaves_the_drawer(self):
        # An invoice-less return is priced off the sale lines it consumes (#2089), so this branch has to have sold
        # the tablet it gives back: sold on the card, which leaves the drawer figure this test walks untouched.
        self._sale("card", paid=13.60)  # two tablets at 6.80; a card cannot overpay its bill
        back = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "bought elsewhere, brought back",
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "tablet"}]})
        self.assertEqual(200, back.status_code, back.text)
        amount = back.json()["refund_amount"]
        self.assertAlmostEqual(amount, 6.80, places=2, msg="one tablet at today's price, no invoice to price from")
        figures = self._figures()
        self.assertAlmostEqual(figures["cash_refunds"], amount, places=2)
        self.assertAlmostEqual(figures["expected_cash"], 1000.00 - amount, places=2)


if __name__ == "__main__":
    unittest.main()
