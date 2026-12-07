"""Verified rule: wallet money lands in 1010 (bank and cards) and never in the cash drawer."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_wallet_"))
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


class VerifiedWalletSettlement(unittest.TestCase):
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
    def test_wallet_money_lands_in_the_bank_and_never_in_the_drawer(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14", "wallet_fee_pct": "0"}})
        sale = self.sale(payment_method="wallet", amount_paid=228)
        self.assertAlmostEqual(float(sale["total_amount"]), 228.0, 2, f"the bill is {sale['total_amount']}, expected 228.00")
        status, current = self.call("GET", "/api/shifts/current")
        self.assertEqual(status, 200, f"reading the open shift failed: {status} {current}")
        figures = (current.get("shift") or {}).get("figures") or {}
        self.assertAlmostEqual(float(figures.get("cash_sales") or 0), 0.0, 2,
                               f"a wallet payment put {float(figures.get('cash_sales') or 0):.2f} in the cash drawer")
        self.assertAlmostEqual(float(figures.get("expected_cash") or 0), 0.0, 2,
                               f"the drawer opened at 0.00 and took no cash, it expects {float(figures.get('expected_cash') or 0):.2f}")
        status, tb = self.call("GET", "/api/ledger/trial-balance?date_from=2026-12-01&date_to=2026-12-31")
        self.assertEqual(status, 200, f"the trial balance failed: {status} {tb}")
        balances = {a.get("code"): round(abs(float(a.get("balance") or 0)), 2) for a in tb.get("accounts", [])}
        self.assertAlmostEqual(balances.get("1010", 0.0), 228.0, 2,
                               f"account 1010 (bank and cards) holds {balances.get('1010', 0.0):.2f}, expected the 228.00 wallet payment")
        self.assertAlmostEqual(balances.get("1000", 0.0), 0.0, 2,
                               f"account 1000 (cash) holds {balances.get('1000', 0.0):.2f} for a wallet sale, expected 0.00")


if __name__ == "__main__":
    unittest.main()
