"""Verified rule: a stock transfer between branches creates no sale and no VAT, it only moves the stock."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_transfer_"))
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


class VerifiedBranchTransfer(unittest.TestCase):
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
    def test_a_stock_transfer_creates_no_sale_and_no_vat(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        self.sale()
        vat_before = self.call("GET", "/api/reports/vat?month=2026-12")[1]
        status, branches = self.call("GET", "/api/branches")
        self.assertEqual(status, 200, f"listing branches failed: {status} {branches}")
        second = [b for b in (branches if isinstance(branches, list) else branches.get("branches", [])) if b["id"] != 1]
        if second:
            branch2 = second[0]["id"]
        else:
            status, made = self.call("POST", "/api/branches", {"name_en": "VERIFIED 2", "name_ar": "فرع ٢", "code": "VB2"})
            self.assertEqual(status, 200, f"creating branch 2 failed: {status} {made}")
            branch2 = made["id"]
        status, sales_before = self.call("GET", "/api/sales?limit=100")
        count_before = len(sales_before.get("sales", sales_before) if isinstance(sales_before, dict) else sales_before)
        status, moved = self.call("POST", "/api/branches/transfers",
                                  {"from_branch_id": 1, "to_branch_id": branch2,
                                   "medicine_id": self.mid, "batch_id": self.bat, "quantity": 10})
        self.assertEqual(status, 200, f"the transfer failed: {status} {moved}")
        status, sales_after = self.call("GET", "/api/sales?limit=100")
        count_after = len(sales_after.get("sales", sales_after) if isinstance(sales_after, dict) else sales_after)
        self.assertEqual(count_after, count_before,
                         f"the transfer created {count_after - count_before} sale(s); a transfer is not a sale")
        vat_after = self.call("GET", "/api/reports/vat?month=2026-12")[1]
        self.assertAlmostEqual(vat_after["net_tax_due"], vat_before["net_tax_due"], 2,
                               f"the transfer moved VAT: {vat_before['net_tax_due']:.2f} -> {vat_after['net_tax_due']:.2f}")
        status, ledger2 = self.call("GET", f"/api/inventory/stock-ledger?branch_id={branch2}")
        rows2 = [r for r in (ledger2.get("rows") or []) if r.get("medicine_id") == self.mid]
        self.assertTrue(rows2, f"branch {branch2} shows no stock row for the transferred medicine: {ledger2}")
        self.assertAlmostEqual(float(rows2[0].get("transferred_in") or 0), 10.0, 2,
                               f"branch {branch2} shows transferred_in {rows2[0].get('transferred_in')}, expected 10")
        status, ledger1 = self.call("GET", "/api/inventory/stock-ledger?branch_id=1")
        rows1 = [r for r in (ledger1.get("rows") or []) if r.get("medicine_id") == self.mid]
        # the ledger signs an outflow negative (a sale shows sold -2), so the magnitude is what is asserted
        self.assertAlmostEqual(abs(float(rows1[0].get("transferred_out") or 0)), 10.0, 2,
                               f"branch 1 shows transferred_out {rows1[0].get('transferred_out')}, expected 10 out")


if __name__ == "__main__":
    unittest.main()
