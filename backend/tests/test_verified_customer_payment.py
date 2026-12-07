"""Verified rule: a customer payment reduces the debt to the piaster and leaves nothing unreconciled; a payment over the debt is refused and names what is owed."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_payment_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'v.db').as_posix()}"
# the e-invoice tests need the ETA credentials the app reads at import time; the rest ignore them
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "verified-client")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "verified-secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "verified-key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.core.clock as clock  # noqa: E402
from support import move_calendar  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TODAY = date(2026, 12, 7)


class VerifiedCustomerPayment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # every test starts on the fixed day with a clean shop of its own, so one test's sales can
        # never change another test's numbers
        move_calendar(TODAY)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        # the clean seed is asked for around the call only: the demo seed carries its own sales history,
        # and leaving the flag set would change every other test module that imports after this one
        before = {key: os.environ.get(key) for key in ("PHARMACORE_DEMO_DATA", "PHARMACORE_ADMIN_PASSWORD")}
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "admin12345"
        try:
            self.seed()
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
        self.assertEqual(login.status_code, 200, f"the owner login failed: {login.status_code} {login.text}")
        self.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened = self.client.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0}, headers=self.h)
        assert opened.status_code == 200, f"opening the shift failed: {opened.status_code} {opened.text}"

    def seed(self):
        with SessionLocal() as db:
            seed_database(db)
            medicine = Medicine(name_en="VERIFIED-MED", name_ar="دواء", barcode="6221031000099",
                                purchase_price=60, selling_price=100, min_stock=0,
                           tax_treatment="shop", tax_reason_code="shop_default")
            db.add(medicine)
            db.flush()
            batch = MedicineBatch(medicine_id=medicine.id, branch_id=1, batch_number="VB1",
                                  expiry_date=date(2028, 1, 1), quantity=100, initial_quantity=100,
                                  purchase_price=60, selling_price=100, status="active")
            db.add(batch)
            db.commit()
            self.mid, self.bat = medicine.id, batch.id

    def call(self, method, path, body=None, headers=None):
        r = self.client.request(method, path, json=body, headers=headers or self.h)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def sale(self, quantity=2, price=100, **extra):
        body = {"branch_id": 1, "items": [{"medicine_id": self.mid, "quantity": quantity}],
                 "payment_method": "cash", "amount_paid": 228}
        body.update(extra)
        status, sale = self.call("POST", "/api/sales", body)
        self.assertEqual(status, 200, f"sale setup failed: {status} {sale}")
        return sale
    def make_customer(self, name="VERIFIED Debtor", phone="01000000021"):
        status, customer = self.call("POST", "/api/customers",
                                     {"name_en": name, "name_ar": "مدين", "phone": phone, "address": "st"})
        self.assertEqual(status, 200, f"creating the customer failed: {status} {customer}")
        return customer

    def credit_sale(self, customer_id, quantity):
        return self.sale(customer_id=customer_id, quantity=quantity, payment_method="credit", amount_paid=0)

    def test_a_payment_reduces_the_debt_to_the_piaster_and_leaves_nothing_unreconciled(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        customer = self.make_customer()
        self.credit_sale(customer["id"], 2)
        self.credit_sale(customer["id"], 3)
        status, before = self.call("GET", f"/api/customers/{customer['id']}/statement")
        self.assertEqual(status, 200, f"the statement failed: {status} {before}")
        self.assertAlmostEqual(float(before["closing_balance"]), 570.0, 2,
                               f"two credit invoices of 228.00 and 342.00 should close at 570.00, the statement says "
                               f"{float(before['closing_balance']):.2f}")
        self.assertAlmostEqual(float(before["unreconciled"]), 0.0, 2,
                               f"the statement is unreconciled by {float(before['unreconciled']):.2f} before any payment")
        status, payment = self.call("POST", f"/api/customers/{customer['id']}/payments",
                                    {"amount": 150, "payment_method": "cash", "branch_id": 1})
        self.assertEqual(status, 200, f"the payment failed: {status} {payment}")
        self.assertAlmostEqual(float(payment["debt_balance"]), 420.0, 2,
                               f"570.00 less a 150.00 payment should leave 420.00, the API says "
                               f"{float(payment['debt_balance']):.2f}")
        status, after = self.call("GET", f"/api/customers/{customer['id']}/statement")
        self.assertAlmostEqual(float(after["closing_balance"]), 420.0, 2,
                               f"the statement closes at {float(after['closing_balance']):.2f}, expected 420.00")
        self.assertAlmostEqual(float(after["unreconciled"]), 0.0, 2,
                               f"after a payment the statement is unreconciled by {float(after['unreconciled']):.2f}")

    def test_a_payment_over_the_debt_is_refused_and_says_what_is_owed(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        customer = self.make_customer()
        self.credit_sale(customer["id"], 2)
        status, refused = self.call("POST", f"/api/customers/{customer['id']}/payments",
                                    {"amount": 500, "payment_method": "cash", "branch_id": 1})
        self.assertEqual(status, 400, f"taking 500.00 against a 228.00 debt answered {status}, expected 400: {refused}")
        self.assertEqual(refused.get("code"), "payment_exceeds_debt",
                         f"the refusal code is {refused.get('code')}, expected payment_exceeds_debt")
        self.assertIn("228", str(refused.get("detail", "")),
                      f"the refusal does not name the 228.00 owed: {refused.get('detail')}")
        status, exact = self.call("POST", f"/api/customers/{customer['id']}/payments",
                                  {"amount": 228, "payment_method": "cash", "branch_id": 1})
        self.assertEqual(status, 200, f"paying the debt exactly failed: {status} {exact}")
        self.assertAlmostEqual(float(exact["debt_balance"]), 0.0, 2,
                               f"after paying 228.00 exactly the debt is {float(exact['debt_balance']):.2f}")


if __name__ == "__main__":
    unittest.main()
