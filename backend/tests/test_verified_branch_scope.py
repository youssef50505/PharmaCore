"""Verified rule: the owner sees every branch by default and can filter, an employee is refused outside his own branch."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_scope_"))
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


class VerifiedBranchScope(unittest.TestCase):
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
    def test_the_owner_sees_every_branch_and_an_employee_only_his_own(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        status, made = self.call("POST", "/api/branches", {"name_en": "VERIFIED 2", "name_ar": "فرع ٢", "code": "VB2"})
        self.assertEqual(status, 200, f"creating branch 2 failed: {status} {made}")
        branch2 = made["id"]
        with SessionLocal() as db:
            db.add(MedicineBatch(medicine_id=self.mid, branch_id=branch2, batch_number="VB2B",
                                 expiry_date=date(2028, 1, 1), quantity=50, initial_quantity=50,
                                 purchase_price=60, selling_price=100, status="active"))
            db.commit()
        self.sale()
        status, pharmacist = self.call("POST", "/api/users", {
            "username": "verifiedb2", "password": "Passw0rd!23", "full_name_en": "Branch Two",
            "full_name_ar": "فرع ٢", "role": "pharmacist", "branch_id": branch2})
        self.assertEqual(status, 200, f"creating the branch 2 pharmacist failed: {status} {pharmacist}")
        login = self.client.post("/api/auth/login", json={"username": "verifiedb2", "password": "Passw0rd!23"})
        self.assertEqual(login.status_code, 200, f"the branch 2 login failed: {login.status_code} {login.text}")
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened2 = self.call("POST", "/api/shifts/open", {"branch_id": branch2, "opening_cash": 0}, headers=headers)
        self.assertEqual(opened2[0], 200, f"opening branch 2's shift failed: {opened2}")
        status, second = self.call("POST", "/api/sales", {"branch_id": branch2,
                                                          "items": [{"medicine_id": self.mid, "quantity": 3}],
                                                          "payment_method": "cash", "amount_paid": 342}, headers=headers)
        self.assertEqual(status, 200, f"the branch 2 sale failed: {status} {second}")
        status, all_branches = self.call("GET", "/api/reports/analytics?date_from=2026-12-01&date_to=2026-12-31")
        self.assertEqual(status, 200, f"the analytics report failed: {status} {all_branches}")
        status, only_two = self.call("GET", f"/api/reports/analytics?date_from=2026-12-01&date_to=2026-12-31&branch_id={branch2}")
        self.assertEqual(status, 200, f"the filtered report failed: {status} {only_two}")
        everything = float(all_branches["summary"]["total_sales"])
        filtered = float(only_two["summary"]["total_sales"])
        self.assertAlmostEqual(filtered, 342.0, 2, f"branch 2 alone should read 342.00, got {filtered:.2f}")
        self.assertAlmostEqual(everything, 570.0, 2,
                               f"the owner's default should cover both branches (228.00 + 342.00 = 570.00), got {everything:.2f}")
        status, own = self.call("GET", f"/api/reports/analytics?date_from=2026-12-01&date_to=2026-12-31&branch_id={branch2}",
                                headers=headers)
        self.assertEqual(status, 200, f"an employee reading his own branch answered {status}: {own}")
        status, other = self.call("GET", "/api/reports/analytics?date_from=2026-12-01&date_to=2026-12-31&branch_id=1",
                                  headers=headers)
        self.assertEqual(status, 403, f"an employee reading another branch answered {status}, expected 403: {other}")


if __name__ == "__main__":
    unittest.main()
