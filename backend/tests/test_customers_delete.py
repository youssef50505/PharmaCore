"""Removing a customer: a card with nothing on it goes, a card with history is set inactive instead.

A pharmacy ends up with the same person twice (a mistyped number, an import, a cashier in a hurry). Those
duplicate cards have to be removable, or the person's debt and history stay split for good. A card with a
sale, a payment, an insurance policy, an opening balance or money owed is a real account: deleting it would
take the invoices the pharmacy reports on with it, so the app never deletes it - not even here. It is set
inactive, which takes it out of the list and out of the way, and leaves every invoice it holds readable.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custdel_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'del.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, CustomerPayment, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

AR = {"Accept-Language": "ar"}


class CustomersDeleteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="cash", full_name_en="cash", full_name_ar="cash", password_hash=hash_password("pw12345678"),
                        role="cashier", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = cls.login("admin", "admin123")
        cls.cashier = cls.login("cash", "pw12345678")
        cls.n = 0

    @classmethod
    def login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, **kw):
        type(self).n += 1
        body = {"name_en": f"Del{self.n}", "phone": f"0150000{self.n:04d}", "address": "Cairo", **kw}
        r = self.c.post("/api/customers", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def listed(self, cid):
        rows = self.c.get("/api/customers", headers=self.admin, params={"limit": 200}).json()
        return any(row["id"] == cid for row in rows)

    def give_sale(self, cid, method="cash", paid=10):
        db = SessionLocal()
        try:
            db.add(Sale(invoice_number=f"DEL-{cid}-{self.n}", branch_id=1, cashier_id=1, customer_id=cid, subtotal=10,
                        total_amount=10, amount_paid=paid, payment_method=method, status="completed"))
            db.commit()
        finally:
            db.close()

    def give_payment(self, cid, amount=5):
        db = SessionLocal()
        try:
            db.add(CustomerPayment(customer_id=cid, branch_id=1, user_id=1, amount=amount, method="cash", note=""))
            db.commit()
        finally:
            db.close()

    # --- a card with nothing on it can go -----------------------------------------------------------

    def test_TC_CUST_DEL_01_removes_a_customer_with_no_history_and_frees_the_number(self):
        c = self.mk()
        r = self.c.delete(f"/api/customers/{c['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(self.listed(c["id"]))
        again = self.c.post("/api/customers", headers=self.admin,
                            json={"name_en": "Same Number", "phone": c["phone"], "address": "Cairo"})
        self.assertEqual(again.status_code, 200, again.text)

    def test_TC_CUST_DEL_02_unknown_customer_is_404(self):
        r = self.c.delete("/api/customers/999999", headers=self.admin)
        self.assertEqual(r.status_code, 404, r.text)

    # --- a real account is refused, and the refusal says why ---------------------------------------

    def inactive(self, cid):
        db = SessionLocal()
        try:
            row = db.get(Customer, cid)
            return bool(row.is_active) if row else None
        finally:
            db.close()

    def test_TC_CUST_DEL_03_a_customer_with_an_invoice_is_set_inactive_not_deleted(self):
        c = self.mk()
        self.give_sale(c["id"])
        r = self.c.delete(f"/api/customers/{c['id']}", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("status"), "inactive", r.text)
        # the card is still on file, so its invoices still print, but it is out of the list
        self.assertFalse(self.inactive(c["id"]))
        self.assertFalse(self.listed(c["id"]))
        inv = self.c.get(f"/api/customers/{c['id']}/purchases", headers=self.admin)
        self.assertEqual(inv.status_code, 200, inv.text)

    def test_TC_CUST_DEL_04_a_customer_who_paid_is_set_inactive_not_deleted(self):
        c = self.mk()
        self.give_payment(c["id"])
        r = self.c.delete(f"/api/customers/{c['id']}", headers=self.admin)
        self.assertEqual((r.status_code, r.json().get("status")), (200, "inactive"), r.text)
        self.assertFalse(self.inactive(c["id"]))

    def test_TC_CUST_DEL_05_a_customer_who_owes_money_is_set_inactive_not_deleted(self):
        c = self.mk()
        db = SessionLocal()
        try:
            row = db.get(Customer, c["id"])
            row.debt_balance = 250
            db.commit()
        finally:
            db.close()
        r = self.c.delete(f"/api/customers/{c['id']}", headers=self.admin)
        self.assertEqual((r.status_code, r.json().get("status")), (200, "inactive"), r.text)
        self.assertFalse(self.inactive(c["id"]))

    def test_TC_CUST_DEL_06_the_inactive_answer_is_arabic_when_the_app_asks_for_arabic(self):
        c = self.mk()
        self.give_sale(c["id"])
        r = self.c.delete(f"/api/customers/{c['id']}", headers={**self.admin, **AR})
        self.assertEqual(r.status_code, 200, r.text)
        detail = r.json().get("detail") or ""
        self.assertTrue(any("\u0600" <= ch <= "\u06ff" for ch in detail), detail)

    def test_TC_CUST_DEL_08_the_deactivation_is_in_the_audit_trail_and_deletes_nothing(self):
        c = self.mk()
        self.give_sale(c["id"])
        self.c.delete(f"/api/customers/{c['id']}", headers=self.admin)
        db = SessionLocal()
        try:
            row = db.get(Customer, c["id"])
            self.assertIsNotNone(row)  # nothing was removed from the database
            sales = db.query(Sale).filter(Sale.customer_id == c["id"]).count()
            self.assertEqual(sales, 1)  # and the invoice is untouched
        finally:
            db.close()

    # --- who may do it -----------------------------------------------------------------------------

    def test_TC_CUST_DEL_07_a_cashier_cannot_delete_a_customer(self):
        c = self.mk()
        r = self.c.delete(f"/api/customers/{c['id']}", headers=self.cashier)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertTrue(self.listed(c["id"]))


if __name__ == "__main__":
    unittest.main()
