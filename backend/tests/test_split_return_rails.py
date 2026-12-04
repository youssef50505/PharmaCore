"""A return on a split-tender sale gives each rail back its share: the cash leg leaves the drawer, the card leg goes back
to the card. Before, the whole refund was booked on the largest leg, so a 40 cash + 52 card sale returned in full showed
"card 92" and the drawer kept the 40 cash it had already handed back."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_splitrails_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'splitrails.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SaleItem, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SplitReturnRailsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            cls.med_id, cls.price = med.id, float(med.selling_price)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def expected_cash(self):
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]["expected_cash"]

    def closing(self):
        from app.core import clock
        r = self.c.get(f"/api/finance/daily-closing?branch_id=1&day={clock.today().isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["reconciliation"]["net_cash_recorded"]

    def split_sale(self, qty=2, cash=40.0):
        total = round(self.price * qty, 2)
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": qty}], "payment_method": "cash", "amount_paid": total,
            "payments": [{"method": "cash", "amount": cash}, {"method": "card", "amount": round(total - cash, 2)}]})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            item_id = db.query(SaleItem).filter(SaleItem.sale_id == r.json()["id"]).first().id
        return r.json(), item_id, total

    def ret(self, sale_id, item_id, qty):
        r = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={"items": [{"sale_item_id": item_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_full_return_hands_back_the_cash_leg_from_the_drawer(self):
        sale, item, total = self.split_sale(cash=40.0)
        after_sale, closing_after_sale = self.expected_cash(), self.closing()
        self.ret(sale["id"], item, 2)
        self.assertAlmostEqual(after_sale - self.expected_cash(), 40.0, places=2)
        self.assertAlmostEqual(closing_after_sale - self.closing(), 40.0, places=2)

    def test_partial_return_hands_back_its_share_of_each_leg(self):
        sale, item, total = self.split_sale(cash=40.0)
        before = self.expected_cash()
        out = self.ret(sale["id"], item, 1)
        self.assertAlmostEqual(before - self.expected_cash(), 20.0, places=2)  # one of two pieces: half of the 40 cash leg
        self.assertEqual({k: round(v, 2) for k, v in out["rails"].items()}, {"cash": 20.0, "card": round(total / 2 - 20.0, 2)})

    def test_two_returns_add_up_to_exactly_each_leg(self):
        sale, item, total = self.split_sale(qty=3, cash=40.01)
        before = self.expected_cash()
        a, b, c = (self.ret(sale["id"], item, 1) for _ in range(3))
        self.assertAlmostEqual(before - self.expected_cash(), 40.01, places=2)
        self.assertAlmostEqual(sum(x["rails"].get("cash", 0) for x in (a, b, c)), 40.01, places=2)
        self.assertAlmostEqual(sum(x["rails"].get("card", 0) for x in (a, b, c)), round(total - 40.01, 2), places=2)

    def test_ledger_cash_account_moves_with_the_drawer_and_balances(self):
        from app.core import clock
        from app.core.database import SessionLocal as SL
        from app.modules.finance import ledger

        def cash_1000():
            with SL() as db:
                tb = ledger.trial_balance(ledger.journal(db, clock.today(), clock.today()))
            self.assertTrue(tb["balanced"])
            return next((a["balance"] for a in tb["accounts"] if a["code"] == "1000"), 0.0)

        sale, item, total = self.split_sale(cash=40.0)
        before = cash_1000()
        self.ret(sale["id"], item, 2)
        self.assertAlmostEqual(before - cash_1000(), 40.0, places=2)

    def test_single_tender_return_is_unchanged(self):
        total = round(self.price * 2, 2)
        r = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 2}],
                                                            "payment_method": "cash", "amount_paid": total})
        with SessionLocal() as db:
            item = db.query(SaleItem).filter(SaleItem.sale_id == r.json()["id"]).first().id
        before = self.expected_cash()
        out = self.ret(r.json()["id"], item, 2)
        self.assertAlmostEqual(before - self.expected_cash(), total, places=2)
        self.assertEqual(out["refund_method"], "cash")


if __name__ == "__main__":
    unittest.main()
