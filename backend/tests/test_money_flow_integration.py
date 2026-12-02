"""Cross-module money flows end to end: every step must leave the customer or supplier balance,
the stock rows, the shift drawer and the double-entry ledger (/api/ledger/*) in agreement.

Covered flows:
* credit sale -> cash debt payment -> partial return (debt cancelled first, no cash leaves the drawer);
* purchase -> received batches -> POS sale picks the nearest-expiry batch (FEFO) -> return to supplier
  (credit note applies to the balance);
* shift with cash sales, a non-cash rail sale, a debt collection and a cash-out: the drawer total
  and the closed shift's variance must match the ledger movements.

Isolated temporary SQLite database; assertions use deltas on today's trial balance so the seeded
demo data can never pollute them."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_moneyflow_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'moneyflow.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, MedicineBatch, Shift, ShiftMember, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "cashier": ("cashier", "cash123")}
BRANCH = 1
EARLY = (clock.today() + timedelta(days=30)).isoformat()
LATE = (clock.today() + timedelta(days=300)).isoformat()


class MoneyFlowIntegrationTests(unittest.TestCase):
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
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # Dedicated fixtures so nothing the seed created can leak into a delta.
        r = cls.call("admin", "POST", "/api/customers",
                     {"name_en": "Money Flow", "name_ar": "تدفق النقد", "phone": "01000000099", "address": "1 Test St"})
        assert r.status_code == 200, r.text
        cls.customer_id = r.json()["id"]
        cls.med_a = cls.mk_medicine("MF-A-0001", purchase=60.0, sell=100.0, initial=50, batch="MFA1")
        cls.med_b = cls.mk_medicine("MF-B-0001", purchase=20.0, sell=100.0)
        r = cls.call("admin", "POST", "/api/suppliers", {"name_en": "Flow Supplier", "name_ar": "مورد التدفق"})
        assert r.status_code == 200, r.text
        cls.supplier_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def call(cls, role, method, path, body=None):
        return cls.c.request(method, path, json=body, headers=cls.h[role])

    @classmethod
    def mk_medicine(cls, barcode, purchase, sell, initial=0, batch=None):
        body = {"name_en": f"Flow {barcode}", "name_ar": f"دواء {barcode}", "barcode": barcode,
                "purchase_price": purchase, "selling_price": sell, "min_stock": 0}
        if initial:
            body.update(initial_quantity=initial, batch_number=batch, expiry_date=LATE, branch_id=BRANCH)
        r = cls.call("admin", "POST", "/api/medicines", body)
        assert r.status_code == 200, r.text
        return r.json()["id"]

    # --- source-of-truth readers -------------------------------------------

    def tb(self):
        """Today's shop-wide trial balance as {account: (debit, credit)}."""
        day = clock.today().isoformat()
        r = self.call("admin", "GET", f"/api/ledger/trial-balance?date_from={day}&date_to={day}")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["balanced"])
        return {row["code"]: (row["debit"], row["credit"]) for row in data["accounts"]}

    @staticmethod
    def moved(before, after, code):
        bd, bc = before.get(code, (0.0, 0.0))
        ad, ac = after.get(code, (0.0, 0.0))
        return round(ad - bd, 2), round(ac - bc, 2)

    def figures(self):
        r = self.call("admin", "GET", f"/api/shifts/current?branch_id={BRANCH}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["shift"]["figures"]

    def debt(self):
        with SessionLocal() as db:
            return float(db.get(Customer, self.customer_id).debt_balance)

    def supplier_statement(self):
        r = self.call("admin", "GET", f"/api/suppliers/{self.supplier_id}/statement")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def batch_qty(self, med_id, batch_number):
        with SessionLocal() as db:
            b = (db.query(MedicineBatch)
                 .filter(MedicineBatch.medicine_id == med_id, MedicineBatch.batch_number == batch_number).one())
            return b.id, float(b.quantity)

    def stock_moves(self, med_id):
        with SessionLocal() as db:
            return float(sum(m.quantity_change for m in db.query(StockMovement)
                             .filter(StockMovement.medicine_id == med_id).all()))

    def mk_po(self, qty, cost):
        r = self.call("admin", "POST", "/api/purchases",
                      {"supplier_id": self.supplier_id, "branch_id": BRANCH,
                       "items": [{"medicine_id": self.med_b, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def receive(self, po_id, qty, batch, expiry):
        r = self.call("admin", "GET", "/api/purchases")
        item_id = next(p for p in r.json() if p["id"] == po_id)["items"][0]["id"]
        r = self.call("admin", "POST", f"/api/purchases/{po_id}/receive",
                      {"items": [{"item_id": item_id, "quantity_received": qty, "batch_number": batch, "expiry_date": expiry}]})
        self.assertEqual(r.status_code, 200, r.text)

    # --- flow 1: credit sale -> debt payment -> partial return --------------

    def test_1_credit_sale_debt_payment_return_tie(self):
        self.assertEqual(self.call("admin", "POST", "/api/shifts/open",
                                   {"branch_id": BRANCH, "opening_cash": 100}).status_code, 200)
        tb0, fig0 = self.tb(), self.figures()

        r = self.call("cashier", "POST", "/api/sales",
                      {"branch_id": BRANCH, "customer_id": self.customer_id, "payment_method": "credit",
                       "items": [{"medicine_id": self.med_a, "quantity": 2, "unit": "box"}], "amount_paid": 5})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        total, tax = sale["total_amount"], sale["tax_amount"]
        with SessionLocal() as db:  # the cashier's view hides cost; read it from the record
            from app.models import Sale
            cost = float(db.get(Sale, sale["id"]).total_cost)
        debt_after_sale = round(total - 5, 2)

        # customer balance and drawer: the unpaid part is debt, the down payment is drawer cash
        self.assertAlmostEqual(self.debt(), debt_after_sale, places=2)
        fig1 = self.figures()
        self.assertAlmostEqual(fig1["expected_cash"] - fig0["expected_cash"], 5, places=2)
        # ledger: receivable and cash up, sales/VAT/COGS recorded once
        tb1 = self.tb()
        self.assertEqual(self.moved(tb0, tb1, "1100"), (debt_after_sale, 0.0))
        self.assertEqual(self.moved(tb0, tb1, "1000"), (5.0, 0.0))
        self.assertEqual(self.moved(tb0, tb1, "4000"), (0.0, round(total - tax, 2)))
        self.assertEqual(self.moved(tb0, tb1, "2100"), (0.0, round(tax, 2)))
        self.assertEqual(self.moved(tb0, tb1, "5000"), (round(cost, 2), 0.0))
        self.assertEqual(self.moved(tb0, tb1, "1200"), (0.0, round(cost, 2)))

        # a cash debt payment lowers the debt and lands in the same drawer
        r = self.call("admin", "POST", f"/api/customers/{self.customer_id}/payments",
                      {"amount": 10, "method": "cash", "branch_id": BRANCH})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.debt(), debt_after_sale - 10, places=2)
        fig2 = self.figures()
        self.assertAlmostEqual(fig2["cash_debt_collections"] - fig1["cash_debt_collections"], 10, places=2)
        self.assertAlmostEqual(fig2["expected_cash"] - fig1["expected_cash"], 10, places=2)
        tb2 = self.tb()
        self.assertEqual(self.moved(tb1, tb2, "1000"), (10.0, 0.0))
        self.assertEqual(self.moved(tb1, tb2, "1100"), (0.0, 10.0))

        # a partial return smaller than the remaining debt cancels debt only: no cash leaves
        item = sale["items"][0]
        r = self.call("cashier", "POST", f"/api/sales/{sale['id']}/returns",
                      {"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        refund = round(r.json()["refund_amount"], 2)
        debt_before_return = debt_after_sale - 10
        self.assertLess(refund, debt_before_return)
        self.assertAlmostEqual(self.debt(), round(debt_before_return - refund, 2), places=2)
        fig3 = self.figures()
        self.assertAlmostEqual(fig3["cash_refunds"], fig2["cash_refunds"], places=2)
        self.assertAlmostEqual(fig3["expected_cash"], fig2["expected_cash"], places=2)
        tb3 = self.tb()
        self.assertEqual(self.moved(tb2, tb3, "1100"), (0.0, refund))
        sales_returns, vat_back = self.moved(tb2, tb3, "4900")[0], self.moved(tb2, tb3, "2100")[0]
        self.assertAlmostEqual(sales_returns + vat_back, refund, places=2)  # net + tax = the cancelled debt
        self.assertEqual(self.moved(tb2, tb3, "1200"), (60.0, 0.0))   # one box back on the shelf at cost
        self.assertEqual(self.moved(tb2, tb3, "5000"), (0.0, 60.0))

        # stock agrees: the box is back on the batch and the movement log nets to -1
        _, qty = self.batch_qty(self.med_a, "MFA1")
        self.assertEqual(qty, 49.0)
        self.assertEqual(self.stock_moves(self.med_a), qty)  # the movement log explains every box on the shelf

        # the statement closes on the same number as the balance and the ledger's receivable movement
        st = self.call("admin", "GET", f"/api/customers/{self.customer_id}/statement").json()
        self.assertAlmostEqual(st["closing_balance"], self.debt(), places=2)
        d1100, c1100 = self.moved(tb0, self.tb(), "1100")
        self.assertAlmostEqual(d1100 - c1100, self.debt(), places=2)

    # --- flow 2: purchase -> batch -> FEFO sale -> return to supplier --------

    def ensure_shift_open(self):
        """Open the branch drawer when no earlier test did: each test owns its own state."""
        cur = self.call("admin", "GET", f"/api/shifts/current?branch_id={BRANCH}").json().get("shift")
        if cur:
            return
        r = self.call("admin", "POST", "/api/shifts/open", {"branch_id": BRANCH, "opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)

    def test_2_purchase_fefo_sale_supplier_return_tie(self):
        self.ensure_shift_open()
        tb0, fig0 = self.tb(), self.figures()

        po1 = self.mk_po(qty=10, cost=20.0)
        self.receive(po1, 10, batch="FEFO-E", expiry=EARLY)
        po2 = self.mk_po(qty=10, cost=25.0)
        self.receive(po2, 10, batch="FEFO-L", expiry=LATE)
        self.assertAlmostEqual(self.supplier_statement()["balance_due"], 450.0, places=2)
        tb1 = self.tb()
        self.assertEqual(self.moved(tb0, tb1, "1200"), (450.0, 0.0))   # inventory in
        self.assertEqual(self.moved(tb0, tb1, "2000"), (0.0, 450.0))   # owed to the supplier

        # a cash supplier payment moves money out of the drawer and the payable down together
        r = self.call("admin", "POST", "/api/suppliers/payments",
                      {"supplier_id": self.supplier_id, "amount": 100, "payment_method": "cash", "branch_id": BRANCH})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(self.supplier_statement()["balance_due"], 350.0, places=2)
        fig1 = self.figures()
        self.assertAlmostEqual(fig1["cash_supplier_payments"] - fig0["cash_supplier_payments"], 100, places=2)
        self.assertAlmostEqual(fig1["expected_cash"] - fig0["expected_cash"], -100, places=2)
        tb2 = self.tb()
        self.assertEqual(self.moved(tb1, tb2, "2000"), (100.0, 0.0))
        self.assertEqual(self.moved(tb1, tb2, "1000"), (0.0, 100.0))

        # the POS sale must pick the nearest-expiry batch first (FEFO) and cost it at that batch's cost
        r = self.call("cashier", "POST", "/api/sales",
                      {"branch_id": BRANCH, "payment_method": "cash", "amount_paid": 100000,
                       "items": [{"medicine_id": self.med_b, "quantity": 4, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(sale["items"][0]["batch_number"], "FEFO-E")
        with SessionLocal() as db:  # the cashier's view hides cost; read it from the record
            from app.models import Sale
            cost = float(db.get(Sale, sale["id"]).total_cost)
        self.assertAlmostEqual(cost, 80.0, places=2)  # 4 x 20 from FEFO-E
        _, qty_e = self.batch_qty(self.med_b, "FEFO-E")
        bid_l, qty_l = self.batch_qty(self.med_b, "FEFO-L")
        self.assertEqual((qty_e, qty_l), (6.0, 10.0))
        tb3 = self.tb()
        self.assertEqual(self.moved(tb2, tb3, "1000"), (round(sale["total_amount"], 2), 0.0))
        self.assertEqual(self.moved(tb2, tb3, "5000"), (80.0, 0.0))
        self.assertEqual(self.moved(tb2, tb3, "1200"), (0.0, 80.0))

        # returning two boxes from the later batch credits the payable and takes the stock out
        r = self.call("admin", "POST", f"/api/suppliers/{self.supplier_id}/returns",
                      {"batch_id": bid_l, "quantity": 2, "reason": "damaged"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["applied_to_balance"], r.json()["unapplied_credit"]), (50.0, 0.0))
        self.assertAlmostEqual(self.supplier_statement()["balance_due"], 300.0, places=2)
        _, qty_l = self.batch_qty(self.med_b, "FEFO-L")
        self.assertEqual(qty_l, 8.0)
        tb4 = self.tb()
        self.assertEqual(self.moved(tb3, tb4, "2000"), (50.0, 0.0))
        self.assertEqual(self.moved(tb3, tb4, "1200"), (0.0, 50.0))

        # stock agrees: movements net to the boxes on the two batches, and the ledger's inventory
        # movement equals the remaining stock valued at batch cost
        self.assertEqual(self.stock_moves(self.med_b), 6.0 + 8.0)  # +10 +10 -4 -2
        self.assertEqual(6 * 20.0 + 8 * 25.0, 320.0)
        d1200, c1200 = self.moved(tb0, self.tb(), "1200")
        self.assertAlmostEqual(d1200 - c1200, 320.0, places=2)

    # --- flow 3: shift close with cash-out -----------------------------------

    def ensure_customer_debt(self, minimum=7.0):
        """Give the dedicated customer enough debt for a cash collection: earlier flows may not have run."""
        st = self.call("admin", "GET", f"/api/customers/{self.customer_id}/statement").json()
        if float(st["closing_balance"]) >= minimum:
            return
        r = self.call("cashier", "POST", "/api/sales",
                      {"branch_id": BRANCH, "customer_id": self.customer_id, "payment_method": "credit",
                       "items": [{"medicine_id": self.med_a, "quantity": 1, "unit": "box"}], "amount_paid": 0})
        self.assertEqual(r.status_code, 200, r.text)

    def test_3_shift_close_with_cashout_ties(self):
        # close the shift the other flows ran under: exact count, zero variance
        self.ensure_shift_open()
        cur = self.call("admin", "GET", f"/api/shifts/current?branch_id={BRANCH}").json()["shift"]
        r = self.call("admin", "POST", f"/api/shifts/{cur['id']}/close", {"counted_cash": cur["figures"]["expected_cash"]})
        self.assertEqual(r.status_code, 200, r.text)

        self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "0"}})
        sid = self.call("shift_manager", "POST", "/api/shifts/open",
                        {"branch_id": BRANCH, "opening_cash": 1000}).json()["id"]
        self.ensure_customer_debt()
        tb0 = self.tb()

        r = self.call("cashier", "POST", "/api/sales",
                      {"branch_id": BRANCH, "payment_method": "cash", "amount_paid": 100000,
                       "items": [{"medicine_id": self.med_a, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        cash_total = r.json()["total_amount"]
        r = self.call("cashier", "POST", "/api/sales",
                      {"branch_id": BRANCH, "payment_method": "instapay", "amount_paid": cash_total,
                       "items": [{"medicine_id": self.med_a, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        instapay_total = r.json()["total_amount"]
        self.assertEqual(self.call("admin", "POST", f"/api/customers/{self.customer_id}/payments",
                                   {"amount": 7, "method": "cash", "branch_id": BRANCH}).status_code, 200)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out",
                      {"category": "utilities", "description": "Electricity bill", "amount": 350, "reference_no": "MF-1"})
        self.assertEqual(r.status_code, 200, r.text)

        # the drawer: opening + cash sales + debt cash - cash-out; the instapay sale stays off the cash rail
        fig = self.figures()
        self.assertAlmostEqual(fig["cash_sales"], cash_total, places=2)
        self.assertAlmostEqual(fig["cash_debt_collections"], 7.0, places=2)
        self.assertAlmostEqual(fig["cash_expenses"], 350.0, places=2)
        self.assertAlmostEqual(fig["expected_cash"], round(1000 + cash_total + 7 - 350, 2), places=2)
        by_method = {m["method"]: m["amount"] for m in fig["by_method"]}
        self.assertAlmostEqual(by_method.get("instapay", 0.0), instapay_total, places=2)

        # the ledger: the cash-out is an expense against drawer cash, the instapay sale is bank money
        tb1 = self.tb()
        self.assertEqual(self.moved(tb0, tb1, "6300"), (350.0, 0.0))
        d1010, _ = self.moved(tb0, tb1, "1010")
        self.assertAlmostEqual(d1010, instapay_total, places=2)
        d1000, c1000 = self.moved(tb0, tb1, "1000")
        self.assertAlmostEqual(d1000 - c1000, round(cash_total + 7 - 350, 2), places=2)

        # blind close with the exact drawer: zero variance in history, cash-outs attached
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close",
                      {"counted_cash": fig["expected_cash"]})
        self.assertEqual(r.status_code, 200, r.text)
        hist = [x for x in self.call("admin", "GET", "/api/shifts").json() if x["id"] == sid][0]
        self.assertEqual(hist["difference"], 0)
        self.assertAlmostEqual(hist["expected_cash"], fig["expected_cash"], places=2)
        self.assertEqual(len(hist["cash_outs"]), 1)
        # the stock of the two sales is gone for good
        _, qty = self.batch_qty(self.med_a, "MFA1")
        self.assertEqual(qty, 47.0)


if __name__ == "__main__":
    unittest.main()
