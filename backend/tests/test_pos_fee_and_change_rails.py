"""Adversarial-lane regressions (Dec 2):

1. A single-tender card/instapay/wallet overpay must leave the drawer and the ledger in agreement (neither
   moves: no cash leg ever entered the drawer).
2. A split-tender sale with a small wallet leg was charged the wallet fee on the WHOLE bill instead of
   the part the wallet leg settles, and an exact split tender was rejected as underpaid.
3. The ledger booked a whole split-tender sale to the account of its largest leg (or to cash), so cash and bank
   disagreed with the drawer and the rails. Each leg now lands on its own account, for sales and refunds.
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

    def test_non_cash_overtender_is_refused_and_leaves_drawer_and_ledger_alone(self):
        # #1486: a card/instapay/wallet leg cannot be paid above the bill, so this overtender no longer books at all.
        # What this test protects is unchanged - no cash leg means the drawer and the books never move - and it is now
        # proved by the refusal: nothing is sold, nothing enters the drawer, nothing reaches the ledger.
        total = self.price_of()
        for method, extra in (("card", 50), ("instapay", 25), ("wallet", 26)):
            before_fig = self.figures()["expected_cash"]
            before_close = self.closing_cash()
            before_sales = len(self.c.get("/api/sales", headers=type(self).h).json())
            r = self.c.post("/api/sales", headers=type(self).h, json={
                "branch_id": 1, "payment_method": method, "amount_paid": round(total + extra, 2),
                "items": [{"medicine_id": type(self).med_id, "quantity": 1}]})
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "payment_overpay_not_cash", r.text)
            self.assertAlmostEqual(self.figures()["expected_cash"] - before_fig, 0.0, places=2)
            self.assertAlmostEqual(self.closing_cash() - before_close, 0.0, places=2)
            self.assertEqual(len(self.c.get("/api/sales", headers=type(self).h).json()), before_sales, "a refused overtender must not book a sale")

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

    def tb_move(self, code, before, after):
        b = before.get(code, (0.0, 0.0)); a = after.get(code, (0.0, 0.0))
        return round((a[0] - b[0]) - (a[1] - b[1]), 2)

    def trial(self):
        from app.core import clock
        day = clock.today().isoformat()
        r = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["balanced"])
        return {row["code"]: (row["debit"], row["credit"]) for row in r.json()["accounts"]}

    def split(self, legs):
        return self.sale(payment_method="cash", amount_paid=0, payments=[{"method": m, "amount": a} for m, a in legs])

    def test_split_legs_hit_their_own_ledger_account_and_the_drawer_agrees(self):
        total = self.price_of()
        for legs in ([("cash", 500), ("instapay", 40)],      # change comes out of the drawer, stored method is cash
                     [("cash", 50), ("card", total - 50 + 10)],  # stored method is the larger card leg
                     [("cash", total - 40), ("wallet", 41)]):
            tb0, fig0 = self.trial(), self.figures()["expected_cash"]
            self.split(legs)
            tb1, fig1 = self.trial(), self.figures()["expected_cash"]
            self.assertAlmostEqual(self.tb_move("1000", tb0, tb1), fig1 - fig0, places=2, msg=str(legs))
            self.assertGreater(self.tb_move("1010", tb0, tb1), 0, msg=str(legs))

    def test_an_insured_sale_is_not_a_split_for_the_ledger_rails(self):
        h = type(self).h
        co = self.c.post("/api/insurance/companies", headers=h, json={"name_en": "RailsCo", "default_coverage_pct": 70}).json()["id"]
        cust = self.c.post("/api/customers", headers=h, json={"name_en": "RailsCust", "phone": "01100000991", "address": "12 Nile Street"}).json()["id"]
        pol = self.c.post(f"/api/customers/{cust}/policies", headers=h, json={"company_id": co}).json()["id"]
        for method in ("cash",):
            tb0, fig0 = self.trial(), self.figures()["expected_cash"]
            r = self.c.post("/api/sales", headers=h, json={"branch_id": 1, "customer_id": cust, "payment_method": method, "amount_paid": 100000,
                                                          "insurance_policy_id": pol, "items": [{"medicine_id": type(self).med_id, "quantity": 1}]})
            self.assertEqual(r.status_code, 200, r.text)
            tb1, fig1 = self.trial(), self.figures()["expected_cash"]
            self.assertAlmostEqual(self.tb_move("1000", tb0, tb1), fig1 - fig0, places=2, msg=method)
            # the company's share is owed (1110), never bank money
            self.assertAlmostEqual(self.tb_move("1010", tb0, tb1), 0.0, places=2, msg=method)

    def test_refund_of_a_split_sale_sends_each_leg_back_on_its_rail(self):
        total = self.price_of()
        sale = self.split([("cash", 50), ("card", total - 50 + 10)])
        tb0, fig0 = self.trial(), self.figures()["expected_cash"]
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=type(self).h, json={"reason": "probe"})
        self.assertEqual(r.status_code, 200, r.text)
        tb1, fig1 = self.trial(), self.figures()["expected_cash"]
        self.assertAlmostEqual(self.tb_move("1000", tb0, tb1), fig1 - fig0, places=2)


if __name__ == "__main__":
    unittest.main()
