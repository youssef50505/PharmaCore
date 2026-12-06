"""Daily closing: returns are broken down by the rail the money went back on, so a wallet or card statement can be tied."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_rails_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.daily_closing_service import closing_export_rows  # noqa: E402
from support import login_headers  # noqa: E402


def rails_of(block):
    return {row["method"]: Decimal(str(row["amount"])) for row in block.get("by_method", [])}


class ClosingReturnsByRailTests(unittest.TestCase):
    """The day's returns carry the rail each refund went back on: cash out of the drawer, the rest back through the
    card, wallet or instapay the customer paid with. Without it the owner cannot tie a wallet or card settlement."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id = med.id
            cls.price = Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        cls.c.post("/api/shifts/open", headers=cls.pharm,
                   json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500})

    def closing(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def returns(self):
        return self.closing()["returns"]

    def sell(self, qty, method, paid, **extra):
        body = {"branch_id": 1, "payment_method": method, "amount_paid": float(paid),
                "items": [{"medicine_id": self.med_id, "quantity": qty}], **extra}
        r = self.c.post("/api/sales", headers=self.pharm, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_refunded_wallet_sale_shows_on_the_wallet_rail(self):
        before = self.returns()
        total = self.price * 2
        fee = (total * Decimal("0.01")).quantize(Decimal("0.01"))
        sale = self.sell(2, "wallet", total + fee)
        self.assertEqual(self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.pharm).status_code, 200)

        after = self.returns()
        was, now = rails_of(before), rails_of(after)
        self.assertEqual(now.get("wallet", Decimal("0")) - was.get("wallet", Decimal("0")), total)
        self.assertEqual(Decimal(str(after["total"])) - Decimal(str(before["total"])), total)
        self.assertEqual(Decimal(str(after["cash"])) - Decimal(str(before["cash"])), Decimal("0"),
                         "a wallet refund is not drawer cash")
        self.assertEqual(sum(now.values()), Decimal(str(after["total"])), "the rails must add up to what went back")

    def test_a_refunded_split_sale_shows_on_both_rails(self):
        before = self.returns()
        total = self.price * 2
        cash_leg = Decimal("40.00")
        sale = self.sell(2, "cash", total, payments=[{"method": "cash", "amount": float(cash_leg)},
                                                     {"method": "card", "amount": float(total - cash_leg)}])
        self.assertEqual(self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.pharm).status_code, 200)

        after = self.returns()
        was, now = rails_of(before), rails_of(after)
        self.assertEqual(now.get("cash", Decimal("0")) - was.get("cash", Decimal("0")), cash_leg)
        self.assertEqual(now.get("card", Decimal("0")) - was.get("card", Decimal("0")), total - cash_leg)
        self.assertEqual(Decimal(str(after["cash"])) - Decimal(str(before["cash"])), cash_leg)

    def test_a_return_with_no_recorded_rail_posts_without_moving_expected_cash(self):
        """A rail nobody recorded is its own rail, never a guessed cash (#1505).

        A guessed "cash" makes the drawer balance and hides a card refund behind a cash figure: the cashier hands over
        money the card already returned, and the closing shows it as cash that was meant to leave. The unrecorded rail
        posts, expected cash does not move, and the day sheet names it on its own line with its count and its total."""
        before = self.closing()
        expected_before = Decimal(str(before["reconciliation"]["expected_cash"]))
        total_before = Decimal(str(before["returns"]["total"]))

        r = self.c.post("/api/returns", headers=self.pharm,
                        json={"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 1}],
                              "reason": "no rail recorded"})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        self.assertEqual(ret["refund_method"], "unrecorded", "the return is stored with the rail it actually has")

        after = self.closing()
        self.assertEqual(Decimal(str(after["returns"]["total"])) - total_before, Decimal(str(ret["refund_amount"])),
                         "the return is on the day")
        self.assertEqual(Decimal(str(after["reconciliation"]["expected_cash"])), expected_before,
                         "a return with no recorded rail never moves the drawer's expected cash")
        self.assertEqual(after["returns"]["unrecorded_count"] - before["returns"]["unrecorded_count"], 1)
        self.assertEqual(Decimal(str(after["returns"]["unrecorded"])) - Decimal(str(before["returns"]["unrecorded"])),
                         Decimal(str(ret["refund_amount"])))
        # the sheet a cashier and the owner read carries it as its own line, with its count beside it
        rows = closing_export_rows(after, False)
        line = next(r for r in rows if r[0].strip() == "returns with no recorded rail")
        self.assertEqual(line[1], f"{Decimal(str(ret['refund_amount'])):.2f}")
        self.assertGreaterEqual(int(line[2]), 1)

    def test_a_partial_return_shows_on_the_rail_it_paid_back(self):
        before = self.returns()
        total = self.price * 3
        cash_leg = Decimal("40.00")
        sale = self.sell(3, "cash", total, payments=[{"method": "cash", "amount": float(cash_leg)},
                                                     {"method": "card", "amount": float(total - cash_leg)}])
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.pharm, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "one box back"})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        rails = {k: Decimal(str(v)) for k, v in (ret.get("rails") or {}).items()}

        after = self.returns()
        was, now = rails_of(before), rails_of(after)
        for method, amount in rails.items():
            self.assertEqual(now.get(method, Decimal("0")) - was.get(method, Decimal("0")), amount,
                             f"{method} rail of the return is not on the day sheet")
        self.assertEqual(Decimal(str(after["total"])) - Decimal(str(before["total"])),
                         Decimal(str(ret["refund_amount"])))


if __name__ == "__main__":
    unittest.main()
