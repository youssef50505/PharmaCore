"""Customer credit account: debt payments (drawer cash, idempotency, caps) and the running-balance statement."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custacct_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'acct.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class CustomerAccountTests(unittest.TestCase):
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
            db.add(User(username="drv", full_name_en="d", full_name_ar="d", password_hash=hash_password("pw12345678"),
                        role="delivery", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.drv = login(cls.c, "drv", "pw12345678")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def customer(self):
        type(self).n += 1
        r = self.c.post("/api/customers", headers=self.admin, json={"name_en": f"Acct{self.n}", "phone": f"0130000{self.n:04d}", "address": "12 Nile Street"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def credit_sale(self, cust, qty=2, paid=0):
        r = self.c.post("/api/sales", headers=self.admin, json={"branch_id": 1, "customer_id": cust, "payment_method": "credit", "amount_paid": paid,
                                                                "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def pay(self, cust, amount, method="cash", **extra):
        return self.c.post(f"/api/customers/{cust}/payments", headers=self.admin, json={"amount": amount, "method": method, "branch_id": 1, **extra})

    def debt(self, cust):
        rows = self.c.get("/api/customers", headers=self.admin).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        return next(r for r in rows if r["id"] == cust)["debt_balance"]

    def figures(self):
        from app.modules.pos.shift_read_model import shift_figures
        db = SessionLocal()
        try:
            return shift_figures(db, db.query(Shift).filter(Shift.status == "open").first())
        finally:
            db.close()

    def test_payment_lowers_debt_and_cash_goes_into_the_drawer(self):
        cu = self.customer()
        s = self.credit_sale(cu)
        owed = s["total_amount"]
        self.assertAlmostEqual(self.debt(cu), owed, places=2)
        before = self.figures()
        r = self.pay(cu, 1.0)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["debt_balance"], owed - 1.0, places=2)
        after = self.figures()
        self.assertAlmostEqual(after["cash_debt_collections"] - before["cash_debt_collections"], 1.0, places=2)
        self.assertAlmostEqual(after["expected_cash"] - before["expected_cash"], 1.0, places=2)
        card = self.pay(cu, 1.0, method="card")
        self.assertEqual(card.status_code, 200)
        self.assertAlmostEqual(self.figures()["expected_cash"], after["expected_cash"], places=2)  # card never touches the drawer

    def test_cannot_pay_more_than_owed_or_with_a_bad_method_or_as_a_driver(self):
        cu = self.customer()
        self.credit_sale(cu, qty=1)
        over = self.pay(cu, 100000)
        self.assertEqual(over.status_code, 400)
        self.assertEqual(over.json()["code"], "payment_exceeds_debt")
        self.assertEqual(self.pay(cu, 1, method="credit").json()["code"], "payment_method_invalid")
        r = self.c.post(f"/api/customers/{cu}/payments", headers=self.drv, json={"amount": 1, "method": "cash", "branch_id": 1})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.c.get(f"/api/customers/{cu}/statement", headers=self.drv).status_code, 403)

    def test_retry_with_the_same_key_pays_once(self):
        cu = self.customer()
        owed = self.credit_sale(cu)["total_amount"]
        a = self.pay(cu, 2.0, idempotency_key=f"k-{cu}")
        b = self.pay(cu, 2.0, idempotency_key=f"k-{cu}")
        self.assertEqual(a.json()["id"], b.json()["id"])
        self.assertAlmostEqual(self.debt(cu), owed - 2.0, places=2)
        # a reused key is 422 idempotency_key_reused, the same status the middleware and sales/returns/delivery use
        r = self.pay(cu, 3.0, idempotency_key=f"k-{cu}")
        self.assertEqual((r.status_code, r.json().get("code")), (422, "idempotency_key_reused"), r.text)

    def test_a_cash_payment_needs_an_open_shift(self):
        cu = self.customer()
        self.credit_sale(cu)
        sid = self.c.get("/api/shifts/current", headers=self.admin, params={"branch_id": 1}).json()
        db = SessionLocal()
        try:
            sh = db.query(Shift).filter(Shift.status == "open").first()
            sh.status = "closed"
            db.commit()
            r = self.pay(cu, 1.0)
            ok_card = self.pay(cu, 1.0, method="card")
            sh.status = "open"
            db.commit()
        finally:
            db.close()
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "shift_required")
        self.assertEqual(ok_card.status_code, 200)
        self.assertIsNotNone(sid)

    def test_statement_is_a_running_balance_that_reconciles(self):
        cu = self.customer()
        s = self.credit_sale(cu, qty=2, paid=1.0)  # 1 EGP down, the rest is debt
        owed = Decimal(str(s["total_amount"])) - Decimal("1")
        self.pay(cu, 2.0)
        data = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin).json()
        self.assertEqual([x["type"] for x in data["lines"]], ["sale", "payment"])
        self.assertAlmostEqual(data["lines"][0]["debit"], float(owed), places=2)
        self.assertAlmostEqual(data["lines"][1]["balance"], float(owed) - 2.0, places=2)
        self.assertAlmostEqual(data["closing_balance"], data["current_debt_balance"], places=2)
        self.assertEqual(data["unreconciled"], 0)

    def test_statement_lines_carry_arabic_descriptions(self):
        cu = self.customer()
        self.credit_sale(cu, qty=2, paid=1.0)
        self.pay(cu, 2.0)
        data = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin).json()
        self.assertEqual(data["lines"][0]["description"], "Credit sale")
        self.assertEqual(data["lines"][0]["description_ar"], "بيع آجل")
        self.assertEqual(data["lines"][1]["description"], "Payment (cash)")
        self.assertEqual(data["lines"][1]["description_ar"], "دفعة (نقدي)")

    def test_return_on_a_credit_sale_cancels_debt_first_and_shows_on_the_statement(self):
        cu = self.customer()
        s = self.credit_sale(cu, qty=2)
        rows = self.c.get("/api/sales", headers=self.admin).json()
        rows = rows if isinstance(rows, list) else rows["items"]
        item = next(x for x in rows if x["id"] == s["id"])["items"][0]
        r = self.c.post(f"/api/sales/{s['id']}/returns", headers=self.admin, json={"items": [{"sale_item_id": item["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        data = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin).json()
        self.assertEqual([x["type"] for x in data["lines"]], ["sale", "return"])
        self.assertAlmostEqual(data["closing_balance"], self.debt(cu), places=2)
        self.assertEqual(data["unreconciled"], 0)

    def test_a_manual_edit_of_the_balance_is_refused_so_the_statement_keeps_explaining_it(self):
        """The hand edit is what left the statement unable to explain the card (#1484): it is refused now, so the
        balance and the movements that built it stay in step."""
        cu = self.customer()
        s = self.credit_sale(cu)
        self.assertEqual(self.c.post(f"/api/sales/{s['id']}/refund", headers=self.admin).status_code, 200)
        data = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin).json()
        self.assertEqual([x["type"] for x in data["lines"]], ["sale", "refund"])
        self.assertEqual(data["closing_balance"], 0)
        r = self.c.put(f"/api/customers/{cu}", headers=self.admin, json={"debt_balance": 50})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "debt_balance_readonly")
        data = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin).json()
        self.assertEqual(data["unreconciled"], 0)

    def test_period_filter_gives_an_opening_balance(self):
        cu = self.customer()
        self.credit_sale(cu)
        data = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin, params={"from": "2999-01-01"}).json()
        self.assertEqual(data["lines"], [])
        self.assertEqual(data["opening_balance"], data["current_debt_balance"])
        bad = self.c.get(f"/api/customers/{cu}/statement", headers=self.admin, params={"from": "nope"})
        self.assertEqual(bad.json()["code"], "date_invalid")

    def test_daily_closing_counts_the_debt_cash(self):
        cu = self.customer()
        self.credit_sale(cu)
        from datetime import date
        before = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.pay(cu, 3.0)
        after = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(before.status_code, 200, before.text)
        self.assertAlmostEqual(after.json()["debt_collections"]["cash"] - before.json()["debt_collections"]["cash"], 3.0, places=2)


if __name__ == "__main__":
    unittest.main()
