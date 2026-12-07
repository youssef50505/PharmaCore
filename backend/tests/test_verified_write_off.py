"""Verified rule: only the owner may write off a debt (403 for a pharmacist), and never more than is owed (400)."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_writeoff_"))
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


class VerifiedWriteOff(unittest.TestCase):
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
    def test_only_the_owner_may_write_off_and_never_more_than_is_owed(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        status, customer = self.call("POST", "/api/customers",
                                     {"name_en": "VERIFIED Debtor", "name_ar": "مدين", "phone": "01000000003", "address": "st"})
        self.assertEqual(status, 200, f"creating the customer failed: {status} {customer}")
        sale = self.sale(customer_id=customer["id"], payment_method="credit", amount_paid=0)
        self.assertAlmostEqual(sale["total_amount"], 228.0, 2, f"the credit sale total is {sale['total_amount']:.2f}, expected 228.00")
        status, pharmacist = self.call("POST", "/api/users", {
            "username": "verifiedph", "password": "Passw0rd!23", "full_name_en": "Verified Pharmacist",
            "full_name_ar": "صيدلي", "role": "pharmacist", "branch_id": 1})
        self.assertEqual(status, 200, f"creating the pharmacist failed: {status} {pharmacist}")
        login = self.client.post("/api/auth/login", json={"username": "verifiedph", "password": "Passw0rd!23"})
        self.assertEqual(login.status_code, 200, f"the pharmacist login failed: {login.status_code} {login.text}")
        pharmacist_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        status, refused = self.call("POST", f"/api/customers/{customer['id']}/write-off",
                                    {"amount": 228, "reason": "verified"}, headers=pharmacist_headers)
        self.assertEqual(status, 403, f"a pharmacist write-off answered {status}, expected 403: {refused}")
        self.assertEqual(refused.get("code"), "write_off_owner_only",
                         f"a pharmacist write-off answered {refused.get('code')}, expected write_off_owner_only")
        status, too_much = self.call("POST", f"/api/customers/{customer['id']}/write-off",
                                     {"amount": 300, "reason": "verified"})
        self.assertEqual(status, 400, f"writing off 300.00 of a 228.00 debt answered {status}, expected 400: {too_much}")
        self.assertEqual(too_much.get("code"), "write_off_exceeds_debt",
                         f"writing off more than the debt answered {too_much.get('code')}, expected write_off_exceeds_debt")
        status, done = self.call("POST", f"/api/customers/{customer['id']}/write-off", {"amount": 228, "reason": "verified"})
        self.assertEqual(status, 200, f"writing off the exact debt failed: {status} {done}")


if __name__ == "__main__":
    unittest.main()
