"""Verified rule: a shift belongs to one branch - closing one branch's drawer leaves the other open, and a closed drawer refuses a sale."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_shiftbranch_"))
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


class VerifiedShiftBranch(unittest.TestCase):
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
    def test_closing_one_branch_shift_leaves_the_other_open(self):
        status, made = self.call("POST", "/api/branches", {"name_en": "VERIFIED 2", "name_ar": "فرع ٢", "code": "VB2"})
        self.assertEqual(status, 200, f"creating branch 2 failed: {status} {made}")
        branch2 = made["id"]
        with SessionLocal() as db:
            db.add(MedicineBatch(medicine_id=self.mid, branch_id=branch2, batch_number="VB2B",
                                 expiry_date=date(2028, 1, 1), quantity=50, initial_quantity=50,
                                 purchase_price=60, selling_price=100, status="active"))
            db.commit()
        status, pharmacist = self.call("POST", "/api/users", {
            "username": "verifiedsh2", "password": "Passw0rd!23", "full_name_en": "Shift Two",
            "full_name_ar": "وردية ٢", "role": "pharmacist", "branch_id": branch2})
        self.assertEqual(status, 200, f"creating the branch 2 pharmacist failed: {status} {pharmacist}")
        login = self.client.post("/api/auth/login", json={"username": "verifiedsh2", "password": "Passw0rd!23"})
        headers2 = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened2 = self.call("POST", "/api/shifts/open", {"branch_id": branch2, "opening_cash": 0}, headers=headers2)
        self.assertEqual(opened2[0], 200, f"opening branch 2's shift failed: {opened2}")
        status, current = self.call("GET", "/api/shifts/current")
        shift1 = (current.get("shift") or {}).get("id")
        self.assertTrue(shift1, f"branch 1 has no open shift to close: {current}")
        status, closed = self.call("POST", f"/api/shifts/{shift1}/close", {"counted_cash": 0, "notes": "verified"})
        self.assertEqual(status, 200, f"closing branch 1's shift failed: {status} {closed}")
        status, current2 = self.call("GET", "/api/shifts/current", headers=headers2)
        self.assertEqual(status, 200, f"reading branch 2's shift failed: {status} {current2}")
        self.assertEqual((current2.get("shift") or {}).get("status"), "open",
                         f"closing branch 1's drawer changed branch 2's shift to {(current2.get('shift') or {}).get('status')}")
        status, refused = self.call("POST", "/api/sales", {"branch_id": 1,
                                                          "items": [{"medicine_id": self.mid, "quantity": 1}],
                                                          "payment_method": "cash", "amount_paid": 114})
        self.assertEqual(status, 409, f"a sale on a closed drawer answered {status}, expected 409: {refused}")
        self.assertEqual(refused.get("code"), "shift_required",
                         f"a sale on a closed drawer answered {refused.get('code')}, expected shift_required")


if __name__ == "__main__":
    unittest.main()
