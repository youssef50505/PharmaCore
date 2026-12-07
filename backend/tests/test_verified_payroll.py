"""Verified rule: a paid payroll month is frozen, and a month closed in the books refuses the run with 409 period_closed."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_payroll_"))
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


class VerifiedPayroll(unittest.TestCase):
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
                                purchase_price=60, selling_price=100, min_stock=0)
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
    def make_employee(self, salary=5000):
        status, employee = self.call("POST", "/api/users", {
            "username": "verified1", "password": "Passw0rd!23", "full_name_en": "Verified Employee",
            "full_name_ar": "موظف", "email": "v1@example.com", "phone": "01000000002", "role": "assistant",
            "salary": salary, "shift_schedule": "Morning (09:00 - 17:00)", "weekly_off": "Friday", "branch_id": 1})
        self.assertEqual(status, 200, f"creating the employee failed: {status} {employee}")
        return employee

    def row(self, month, live=False):
        status, report = self.call("GET", f"/api/attendance/report?month={month}" + ("&live=true" if live else ""))
        self.assertEqual(status, 200, f"the payroll report failed: {status} {report}")
        return [r for r in report["employees"] if r["user_id"] == self.uid][0]

    def test_a_paid_month_is_frozen_and_a_closed_month_refuses_the_run(self):
        employee = self.make_employee()
        self.uid = employee["id"]
        status, locked = self.call("POST", "/api/payroll/lock", {"month": "2026-11"})
        self.assertEqual(status, 200, f"locking November failed: {status} {locked}")
        status, run = self.call("POST", "/api/payroll/run", {"month": "2026-11", "payment_method": "cash"})
        self.assertEqual(status, 200, f"the payroll run failed: {status} {run}")
        self.assertEqual(run["paid_now"], 1, f"the run paid {run['paid_now']} employees, expected 1")
        self.assertAlmostEqual(run["total_paid_now"], 5000.0, 2,
                               f"the run paid {run['total_paid_now']:.2f}, expected 5000.00 (no statutory settings entered)")
        status, raised = self.call("PUT", f"/api/users/{self.uid}", {"salary": 7000, "salary_reason": "raise"})
        self.assertEqual(status, 200, f"the raise failed: {status} {raised}")
        frozen = self.row("2026-11")
        live = self.row("2026-11", live=True)
        self.assertAlmostEqual(frozen["total_pay"], 5000.0, 2,
                               f"the paid month moved to {frozen['total_pay']:.2f} after a raise to 7000.00")
        self.assertAlmostEqual(live["total_pay"], 7000.0, 2,
                               f"the live recompute shows {live['total_pay']:.2f}, expected 7000.00")
        status, locked_oct = self.call("POST", "/api/payroll/lock", {"month": "2026-10"})
        self.assertEqual(status, 200, f"locking October failed: {status} {locked_oct}")
        status, closed = self.call("POST", "/api/ledger/periods/2026-10/close", {"note": "verified"})
        self.assertEqual(status, 200, f"closing October failed: {status} {closed}")
        status, refused = self.call("POST", "/api/payroll/run", {"month": "2026-10", "payment_method": "cash"})
        self.assertEqual(status, 409, f"paying a closed month answered {status}, expected 409: {refused}")
        self.assertEqual(refused.get("code"), "period_closed",
                         f"paying a closed month answered {refused.get('code')}, expected period_closed")


if __name__ == "__main__":
    unittest.main()
