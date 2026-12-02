"""Adversarial-lane regressions (Dec 2):

1. Change handed back in cash on a single-tender card/instapay/wallet overpay left the drawer but was
   never subtracted from expected cash (shift figures and daily closing), so the drawer always came up
   short by exactly that change and the cashier took the blame.
2. A split-tender sale with a small wallet leg was charged the wallet fee on the WHOLE bill instead of
   the part the wallet leg settles, and an exact split tender was rejected as underpaid.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_changerails_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'changerails.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ChangeAndFeeRails(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def figures(self):
        return self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]

    def closing_cash(self):
        from app.core import clock
        r = self.c.get(f"/api/finance/daily-closing?branch_id=1&day={clock.today().isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["reconciliation"]["net_cash_recorded"]

    def sale(self, **kw):
        body = {"branch_id": 1, "payment_method": "cash",
                "items": [{"medicine_id": type(self).med_id, "quantity": 1}],
                "amount_paid": 0}
        body.update(kw)
        r = self.c.post("/api/sales", headers=type(self).h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def price_of(self, qty=1):
        return self.sale(amount_paid=100000, items=[{"medicine_id": type(self).med_id, "quantity": qty}])["total_amount"]

    def test_card_overpay_change_comes_off_expected_cash(self):
        total = self.price_of()
        before_fig = self.figures()["expected_cash"]
        before_close = self.closing_cash()
        j = self.sale(payment_method="card", amount_paid=round(total + 50, 2))
        self.assertAlmostEqual(j["change_amount"], 50.0, places=2)
        # the drawer received no cash and handed back 50: expected cash drops by the change
        self.assertAlmostEqual(self.figures()["expected_cash"] - before_fig, -50.0, places=2)
        self.assertAlmostEqual(self.closing_cash() - before_close, -50.0, places=2)

    def test_instapay_and_wallet_overpay_change_counted_too(self):
        total = self.price_of()
        for method in ("instapay", "wallet"):
            before = self.figures()["expected_cash"]
            extra = 25 if method == "instapay" else 25 + 1  # wallet tenders the fee on top
            j = self.sale(payment_method=method, amount_paid=round(total + extra, 2))
            change = j["change_amount"]
            self.assertGreater(change, 0)
            self.assertAlmostEqual(self.figures()["expected_cash"] - before, -change, places=2)

    def test_exact_card_payment_has_no_change_and_no_drift(self):
        total = self.price_of()
        before = self.figures()["expected_cash"]
        self.sale(payment_method="card", amount_paid=total)
        self.assertAlmostEqual(self.figures()["expected_cash"] - before, 0.0, places=2)

    def test_split_small_wallet_leg_fee_is_on_the_leg_not_the_bill(self):
        total4 = self.price_of(qty=4)
        r = self.c.post("/api/sales", headers=type(self).h,
                        json={"branch_id": 1, "payment_method": "cash",
                              "items": [{"medicine_id": type(self).med_id, "quantity": 4}],
                              "amount_paid": 0,
                              "payments": [{"method": "cash", "amount": round(total4 - 100, 2)},
                                           {"method": "wallet", "amount": 101}]})  # 100 toward the bill + its 1% fee
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        self.assertAlmostEqual(j["wallet_fee"], 1.0, places=2)  # 1% of the 100 the wallet settles, not of the whole bill
        self.assertAlmostEqual(j["total_amount"], total4, places=2)

    def test_split_exact_tender_with_wallet_leg_is_not_rejected(self):
        total4 = self.price_of(qty=4)
        fee = round(50 * 0.01, 2)  # wallet leg settles 50 of the bill
        r = self.c.post("/api/sales", headers=type(self).h,
                        json={"branch_id": 1, "payment_method": "cash",
                              "items": [{"medicine_id": type(self).med_id, "quantity": 4}],
                              "amount_paid": 0,
                              "payments": [{"method": "cash", "amount": round(total4 - 50, 2)},
                                           {"method": "wallet", "amount": round(50 + fee, 2)}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["wallet_fee"], fee, places=2)

    def test_single_tender_wallet_fee_unchanged(self):
        total = self.price_of()
        r = self.c.post("/api/sales", headers=type(self).h,
                        json={"branch_id": 1, "payment_method": "wallet",
                              "items": [{"medicine_id": type(self).med_id, "quantity": 1}],
                              "amount_paid": round(total * 1.01, 2)})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["wallet_fee"], round(total * 0.01, 2), places=2)


if __name__ == "__main__":
    unittest.main()
