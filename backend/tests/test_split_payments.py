"""Split-tender sales: one invoice paid across cash/card/instapay/wallet legs, drawer and closing math."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_splitpay_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'splitpay.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SplitPaymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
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

    def split_sale(self, legs, qty=2):
        r = self.c.post("/api/sales", headers=type(self).h, json={"branch_id": 1, "payment_method": "cash",
                                                                  "items": [{"medicine_id": type(self).med_id, "quantity": qty}],
                                                                  "amount_paid": 0,
                                                                  "payments": [{"method": m, "amount": a} for m, a in legs]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_split_sale_records_every_leg_and_echoes_them(self):
        # the card leg sits under the bill: a card cannot be paid above it (#1486). 100 is still the largest leg.
        sale = self.split_sale([("cash", 60), ("card", 100)])
        self.assertEqual(sale["payment_method"], "card")  # largest leg keeps the legacy field meaningful
        self.assertEqual(sale["payments"], [{"method": "cash", "amount": 60.0}, {"method": "card", "amount": 100.0}])
        self.assertAlmostEqual(sale["amount_paid"], 160.0, places=2)
        self.assertAlmostEqual(sale["change_amount"], max(0.0, 160.0 - sale["total_amount"]), places=2)
        with SessionLocal() as db:
            rows = db.get(Sale, sale["id"]).payments
            self.assertEqual(len(rows), 2)

    def test_split_cash_leg_lands_in_the_drawer_minus_change(self):
        expected_before = self.figures()["expected_cash"]
        closing_before = self.closing_cash()
        sale = self.split_sale([("cash", 100), ("card", 100)])
        total = sale["total_amount"]
        self.assertLess(total, 200)
        change = 200 - total
        self.assertAlmostEqual(self.figures()["expected_cash"] - expected_before, 100 - change, places=2)
        self.assertAlmostEqual(self.closing_cash() - closing_before, 100 - change, places=2)

    def closing(self):
        from app.core import clock
        return self.c.get(f"/api/finance/daily-closing?branch_id=1&day={clock.today().isoformat()}", headers=self.h).json()

    def test_closing_sales_by_method_exclude_the_change_handed_back(self):
        """The day's gross and cash rail count what the split sale brought in (its total), never the tendered cash."""
        def shift_cash():
            fig = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]
            return {m["method"]: m["amount"] for m in fig.get("by_method", [])}.get("cash", 0.0)
        shift_before = shift_cash()
        before = self.closing()
        cash_before = {m["method"]: m["amount"] for m in before["sales"]["by_method"]}.get("cash", 0.0)
        sale = self.split_sale([("cash", 500), ("card", 100)])  # tendered 600, change comes back out of the drawer
        total = sale["total_amount"]
        self.assertGreater(sale["change_amount"], 0)
        after = self.closing()
        cash_after = {m["method"]: m["amount"] for m in after["sales"]["by_method"]}.get("cash", 0.0)
        self.assertAlmostEqual(after["sales"]["gross"] - before["sales"]["gross"], total, places=2)
        self.assertAlmostEqual(cash_after - cash_before, 500 - sale["change_amount"], places=2)
        self.assertAlmostEqual(after["reconciliation"]["net_cash_recorded"] - before["reconciliation"]["net_cash_recorded"],
                               500 - sale["change_amount"], places=2)
        # the open shift's figures agree with the closing on the cash rail
        self.assertAlmostEqual(shift_cash() - shift_before, cash_after - cash_before, places=2)

    def test_exact_split_leaves_no_change(self):
        expected_before = self.figures()["expected_cash"]
        # probe the price with a single-tender sale, then split the exact amount
        probe = self.c.post("/api/sales", headers=type(self).h, json={"branch_id": 1, "payment_method": "cash",
                                                                      "items": [{"medicine_id": type(self).med_id, "quantity": 1}],
                                                                      "amount_paid": 1000})
        total = probe.json()["total_amount"]
        sale = self.split_sale([("cash", round(total / 2, 2)), ("instapay", round(total - round(total / 2, 2), 2))], qty=1)
        self.assertAlmostEqual(sale["change_amount"], 0.0, places=2)
        self.assertAlmostEqual(self.figures()["expected_cash"] - expected_before,
                               total + round(total / 2, 2), places=2)

    def test_split_must_cover_the_bill(self):
        r = self.c.post("/api/sales", headers=type(self).h, json={"branch_id": 1, "payment_method": "cash",
                                                                  "items": [{"medicine_id": type(self).med_id, "quantity": 2}],
                                                                  "amount_paid": 0,
                                                                  "payments": [{"method": "cash", "amount": 1}]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "payment_insufficient")

    def test_credit_is_not_a_split_leg(self):
        r = self.c.post("/api/sales", headers=type(self).h, json={"branch_id": 1, "payment_method": "cash",
                                                                  "items": [{"medicine_id": type(self).med_id, "quantity": 1}],
                                                                  "amount_paid": 0,
                                                                  "payments": [{"method": "credit", "amount": 10}]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "payment_method_invalid")

    def test_the_wallet_fee_is_on_the_wallet_leg_not_on_the_whole_bill(self):
        """The fee is 1% of what the wallet rail settles, never 1% of the invoice.

        A 100.00 wallet leg behind a 50.00 cash leg settles 86.00 of a 136.00 bill and pays 0.86. Charging the whole
        bill puts the fee on the cash the customer handed over at the counter, which no wallet provider ever saw."""
        sale = self.split_sale([("cash", 50), ("wallet", 100)])
        # the wallet rail settles the 86.00 the 50.00 cash leg left of the 136.00 bill: 1% is 0.86, not 1.36
        self.assertAlmostEqual(sale["wallet_fee"], 0.86, places=2)

    def test_wallet_leg_adds_the_fee(self):
        sale = self.split_sale([("cash", 50), ("wallet", 100)])  # a wallet leg cannot exceed the bill (#1486)
        self.assertGreater(sale["wallet_fee"], 0)

    def test_single_tender_sale_also_writes_one_payment_row(self):
        # a card tender is the bill exactly: only cash can overpay and take change (#1486)
        probe = self.c.post("/api/sales", headers=type(self).h, json={"branch_id": 1, "payment_method": "cash",
                                                                     "items": [{"medicine_id": type(self).med_id, "quantity": 1}],
                                                                     "amount_paid": 1000})
        total = probe.json()["total_amount"]
        r = self.c.post("/api/sales", headers=type(self).h, json={"branch_id": 1, "payment_method": "card",
                                                                  "items": [{"medicine_id": type(self).med_id, "quantity": 1}],
                                                                  "amount_paid": total})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(sale["payments"], [{"method": "card", "amount": total}])
        self.assertAlmostEqual(sale["change_amount"], 0.0, places=2)


if __name__ == "__main__":
    unittest.main()
