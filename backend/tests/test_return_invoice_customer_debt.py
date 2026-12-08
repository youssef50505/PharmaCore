"""#1711: a return without an invoice names the customer, and the customer's unpaid balance is settled before any
cash leaves the drawer.

The invoice-less route had no customer at any layer, so a credit customer who brought back goods they had not paid
for was refunded cash for them and kept the debt: the shop paid twice and every screen agreed with every other one.
The rule now: the return can name the customer, the balance it settles is stored as the return's `debt_part`, and
only what is left after the balance is paid out of the drawer.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retcust_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BRANCH = 1
LATE = (clock.today().replace(year=clock.today().year + 1)).isoformat()
LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}


def _has_arabic(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in s)


class ReturnInvoiceCustomerDebtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # the owner's return limit is the figure the probe used: 100.00 EGP out of the drawer
            row = db.query(SystemSetting).filter(SystemSetting.key == "cash_out_approval_threshold").first()
            if row is None:
                db.add(SystemSetting(key="cash_out_approval_threshold", value="100"))
            else:
                row.value = "100"
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (role, r.text)
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.n = 0
        cls.med_n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def call(cls, role, method, path, body=None):
        return cls.c.request(method, path, json=body, headers=cls.h[role])

    @classmethod
    def mk_medicine(cls, purchase, sell):
        """A medicine of its own per test: the invoice-less return is capped by what was sold in this branch and has
        not come back yet, so a shared medicine would only be returnable once."""
        cls.med_n += 1
        barcode = f"RC-{cls.med_n:04d}"
        r = cls.call("admin", "POST", "/api/medicines",
                     {"name_en": f"Return {barcode}", "name_ar": f"مرتجع {barcode}", "barcode": barcode,
                      "purchase_price": purchase, "selling_price": sell, "min_stock": 0,
                      "initial_quantity": 20, "batch_number": f"B{barcode}", "expiry_date": LATE, "branch_id": BRANCH})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    # --- helpers -----------------------------------------------------------

    def open_shift(self, opening=1000.0):
        cur = self.call("admin", "GET", f"/api/shifts/current?branch_id={BRANCH}").json().get("shift")
        if cur:
            return
        r = self.call("admin", "POST", "/api/shifts/open", {"branch_id": BRANCH, "opening_cash": opening})
        self.assertEqual(r.status_code, 200, r.text)

    def figures(self):
        r = self.call("admin", "GET", f"/api/shifts/current?branch_id={BRANCH}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["shift"]["figures"]

    def customer(self, name="Return Cust"):
        type(self).n += 1
        r = self.call("admin", "POST", "/api/customers",
                      {"name_en": f"{name}{self.n}", "phone": f"0145000{self.n:04d}", "address": "5 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def debt(self, customer_id):
        with SessionLocal() as db:
            return float(db.get(Customer, customer_id).debt_balance)

    def credit_sale(self, customer_id, med_id, qty=1):
        r = self.call("admin", "POST", "/api/sales",
                      {"branch_id": BRANCH, "customer_id": customer_id, "payment_method": "credit", "amount_paid": 0,
                       "items": [{"medicine_id": med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def invoice_less_return(self, items, customer_id=None, method="cash", reason="brought it back without the invoice"):
        body = {"branch_id": BRANCH, "items": items, "refund_method": method, "reason": reason}
        if customer_id is not None:
            body["customer_id"] = customer_id
        r = self.call("pharmacist", "POST", "/api/returns", body)
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        if out.get("pending"):
            # above the owner's limit: the owner approves the return the pharmacist asked for
            a = self.call("admin", "POST", f"/api/return-approval-requests/{out['request_id']}/approve", {})
            self.assertEqual(a.status_code, 200, a.text)
            return a.json()["sale_return"]
        return out

    def statement(self, customer_id):
        r = self.call("admin", "GET", f"/api/customers/{customer_id}/statement")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # --- the defect --------------------------------------------------------

    def test_a_credit_customer_is_not_paid_cash_for_goods_they_never_paid_for(self):
        self.open_shift()
        cust = self.customer()
        med = self.mk_medicine(200.0, 500.0)
        self.credit_sale(cust, med)
        self.assertAlmostEqual(self.debt(cust), 500.0, places=2)
        fig_before = self.figures()

        ret = self.invoice_less_return([{"medicine_id": med, "quantity": 1}], customer_id=cust)

        # the return names the customer and carries the balance it settled
        self.assertEqual(ret["customer_id"], cust)
        self.assertAlmostEqual(ret["refund_amount"], 500.0, places=2)
        self.assertAlmostEqual(ret["debt_part"], 500.0, places=2)
        # the card is cleared and no cash left the drawer
        self.assertAlmostEqual(self.debt(cust), 0.0, places=2)
        fig_after = self.figures()
        self.assertAlmostEqual(fig_after["cash_refunds"], fig_before["cash_refunds"], places=2)
        self.assertAlmostEqual(fig_after["expected_cash"], fig_before["expected_cash"], places=2)

        # the statement explains the balance instead of leaving a gap (#1484)
        st = self.statement(cust)
        self.assertAlmostEqual(st["closing_balance"], 0.0, places=2)
        self.assertAlmostEqual(st["current_debt_balance"], 0.0, places=2)
        self.assertAlmostEqual(st["unreconciled"], 0.0, places=2)
        self.assertTrue(any(line["type"] == "return" and line["reference"] == ret["return_number"]
                            for line in st["lines"]), st["lines"])

    def test_a_return_larger_than_the_balance_pays_only_the_remainder_in_cash(self):
        self.open_shift()
        cust = self.customer()
        small, big = self.mk_medicine(40.0, 100.0), self.mk_medicine(200.0, 500.0)
        self.credit_sale(cust, small)  # 100.00 of debt
        # the big box was sold for cash, so it is returnable; the debt it has to settle is smaller than it
        self.call("admin", "POST", "/api/sales",
                  {"branch_id": BRANCH, "customer_id": cust, "payment_method": "cash", "amount_paid": 500,
                   "items": [{"medicine_id": big, "quantity": 1}]})
        self.assertAlmostEqual(self.debt(cust), 100.0, places=2)
        fig_before = self.figures()

        ret = self.invoice_less_return([{"medicine_id": big, "quantity": 1}], customer_id=cust)

        self.assertAlmostEqual(ret["debt_part"], 100.0, places=2)
        self.assertAlmostEqual(ret["refund_amount"], 500.0, places=2)
        self.assertAlmostEqual(self.debt(cust), 0.0, places=2)
        fig_after = self.figures()
        self.assertAlmostEqual(fig_after["cash_refunds"] - fig_before["cash_refunds"], 400.0, places=2)
        self.assertAlmostEqual(fig_after["expected_cash"] - fig_before["expected_cash"], -400.0, places=2)

    def test_a_customer_with_no_balance_is_still_paid_in_cash(self):
        self.open_shift()
        cust = self.customer()
        med = self.mk_medicine(40.0, 100.0)
        self.call("admin", "POST", "/api/sales",
                  {"branch_id": BRANCH, "customer_id": cust, "payment_method": "cash", "amount_paid": 100,
                   "items": [{"medicine_id": med, "quantity": 1}]})
        fig_before = self.figures()

        ret = self.invoice_less_return([{"medicine_id": med, "quantity": 1}], customer_id=cust)

        self.assertEqual(ret["customer_id"], cust)
        self.assertAlmostEqual(ret["debt_part"], 0.0, places=2)
        fig_after = self.figures()
        self.assertAlmostEqual(fig_after["cash_refunds"] - fig_before["cash_refunds"], 100.0, places=2)

    def test_a_return_without_a_customer_is_unchanged(self):
        self.open_shift()
        med = self.mk_medicine(40.0, 100.0)
        self.call("admin", "POST", "/api/sales",
                  {"branch_id": BRANCH, "payment_method": "cash", "amount_paid": 100,
                   "items": [{"medicine_id": med, "quantity": 1}]})
        fig_before = self.figures()
        ret = self.invoice_less_return([{"medicine_id": med, "quantity": 1}])
        self.assertIsNone(ret.get("customer_id"))
        fig_after = self.figures()
        self.assertAlmostEqual(fig_after["cash_refunds"] - fig_before["cash_refunds"], 100.0, places=2)

    def test_an_unknown_customer_is_refused_in_arabic_and_english(self):
        self.open_shift()
        med = self.mk_medicine(40.0, 100.0)
        r = self.call("pharmacist", "POST", "/api/returns",
                      {"branch_id": BRANCH, "customer_id": 999999, "refund_method": "cash",
                       "items": [{"medicine_id": med, "quantity": 1}]})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "customer_not_found")
        self.assertTrue(_has_arabic(r.json()["detail"]))


if __name__ == "__main__":
    unittest.main()
