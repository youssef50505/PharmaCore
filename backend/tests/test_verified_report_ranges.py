"""Verified rule: the sales-by-medicine report and finance/summary both honour the date range - a sale outside it counts for nothing."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_ranges_"))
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


class VerifiedReportRanges(unittest.TestCase):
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
    def test_both_reports_ignore_a_sale_outside_the_range(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        self.sale()
        december_med = self.call("GET", "/api/reports/sales-by-medicine?date_from=2026-12-01&date_to=2026-12-31")[1]
        december_fin = self.call("GET", "/api/finance/summary?date_from=2026-12-01&date_to=2026-12-31")[1]
        rows = [r for r in december_med.get("rows", []) if r.get("medicine_id") == self.mid]
        self.assertTrue(rows, f"December has no row for the medicine that sold: {december_med}")
        self.assertAlmostEqual(float(rows[0]["revenue"]), 200.0, 2,
                               f"sales-by-medicine shows {float(rows[0]['revenue']):.2f} of revenue for December, expected 200.00")
        self.assertAlmostEqual(float(december_fin["pnl"]["revenue"]), 200.0, 2,
                               f"finance/summary shows {float(december_fin['pnl']['revenue']):.2f} of revenue for December, "
                               f"expected 200.00")
        november_med = self.call("GET", "/api/reports/sales-by-medicine?date_from=2026-11-01&date_to=2026-11-30")[1]
        november_fin = self.call("GET", "/api/finance/summary?date_from=2026-11-01&date_to=2026-11-30")[1]
        november_rows = [r for r in november_med.get("rows", []) if r.get("medicine_id") == self.mid]
        november_revenue = float(november_rows[0]["revenue"]) if november_rows else 0.0
        self.assertAlmostEqual(november_revenue, 0.0, 2,
                               f"a December sale shows {november_revenue:.2f} of revenue in November's sales-by-medicine")
        self.assertAlmostEqual(float(november_fin["pnl"]["revenue"]), 0.0, 2,
                               f"a December sale shows {float(november_fin['pnl']['revenue']):.2f} of revenue in November's "
                               f"finance/summary")


if __name__ == "__main__":
    unittest.main()
