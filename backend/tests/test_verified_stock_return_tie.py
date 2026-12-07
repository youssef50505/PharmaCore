"""Verified rule: a return puts the units back in stock and reverses the cost of sales to zero."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_returntie_"))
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


class VerifiedStockReturnTie(unittest.TestCase):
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
    def batch_quantity(self):
        from app.models import MedicineBatch
        with SessionLocal() as db:
            return float(db.get(MedicineBatch, self.bat).quantity)

    def test_a_return_puts_the_units_back_and_reverses_the_cost(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        sale = self.sale()
        status, after_sale = self.call("GET", "/api/inventory/stock-ledger?branch_id=1")
        row = [r for r in (after_sale.get("rows") or []) if r.get("medicine_id") == self.mid][0]
        self.assertAlmostEqual(abs(float(row.get("sold") or 0)), 2.0, 2,
                               f"the ledger records {row.get('sold')} sold units, expected 2")
        self.assertAlmostEqual(float(self.batch_quantity()), 98.0, 2,
                               f"two units sold from 100 leave 98 in the batch, it holds {self.batch_quantity()}")
        status, tb_sale = self.call("GET", "/api/ledger/trial-balance?date_from=2026-12-01&date_to=2026-12-31")
        cogs_sale = abs(float({a.get("code"): a.get("balance") for a in tb_sale.get("accounts", [])}.get("5000") or 0))
        self.assertAlmostEqual(cogs_sale, 120.0, 2,
                               f"two units at a 60.00 cost is 120.00 of cost of sales, the ledger says {cogs_sale:.2f}")
        status, ret = self.call("POST", f"/api/sales/{sale['id']}/returns",
                                {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 2}], "reason": "verified"})
        self.assertEqual(status, 200, f"the return failed: {status} {ret}")
        status, after_return = self.call("GET", "/api/inventory/stock-ledger?branch_id=1")
        row = [r for r in (after_return.get("rows") or []) if r.get("medicine_id") == self.mid][0]
        self.assertAlmostEqual(float(self.batch_quantity()), 100.0, 2,
                               f"a full return should put the stock back to 100, the batch holds {self.batch_quantity()}")
        self.assertAlmostEqual(abs(float(row.get("customer_returned") or 0)), 2.0, 2,
                               f"the ledger records {row.get('customer_returned')} customer-returned units, expected 2")
        self.assertAlmostEqual(float(row.get("opening") or 0), float(row.get("closing") or 0), 2,
                               f"the sale and its full return should leave the ledger's closing where it started: "
                               f"opening {row.get('opening')}, closing {row.get('closing')}")
        status, tb_return = self.call("GET", "/api/ledger/trial-balance?date_from=2026-12-01&date_to=2026-12-31")
        balances = {a.get("code"): float(a.get("balance") or 0) for a in tb_return.get("accounts", [])}
        self.assertAlmostEqual(abs(balances.get("5000", 0.0)), 0.0, 2,
                               f"a full return reverses the cost of sales, account 5000 still holds {abs(balances.get('5000', 0.0)):.2f}")


if __name__ == "__main__":
    unittest.main()
