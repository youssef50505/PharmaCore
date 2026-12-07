"""Verified rule: merging two customer cards adds their debts, keeps both invoices on one statement, and account 1100 agrees."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_merge_"))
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


class VerifiedCustomerMerge(unittest.TestCase):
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
    def customer(self, name, phone):
        status, made = self.call("POST", "/api/customers",
                                 {"name_en": name, "name_ar": "عميل", "phone": phone, "address": "st"})
        self.assertEqual(status, 200, f"creating {name} failed: {status} {made}")
        return made

    def test_merging_two_cards_adds_their_debts_and_the_receivables_agree(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "0"}})
        source = self.customer("VERIFIED Source", "01000000031")
        target = self.customer("VERIFIED Target", "01000000032")
        self.sale(customer_id=source["id"], quantity=2, payment_method="credit", amount_paid=0)
        self.sale(customer_id=target["id"], quantity=3, payment_method="credit", amount_paid=0)
        status, preview = self.call("POST", "/api/customers/merge/preview",
                                    {"source_id": source["id"], "target_id": target["id"]})
        self.assertEqual(status, 200, f"the merge preview failed: {status} {preview}")
        self.assertAlmostEqual(float(preview["source"]["debt_balance"]), 200.0, 2,
                               f"the source card owes {float(preview['source']['debt_balance']):.2f}, expected 200.00")
        self.assertAlmostEqual(float(preview["target"]["debt_balance"]), 300.0, 2,
                               f"the target card owes {float(preview['target']['debt_balance']):.2f}, expected 300.00")
        status, merged = self.call("POST", "/api/customers/merge",
                                   {"source_id": source["id"], "target_id": target["id"],
                                    "snapshot": preview.get("snapshot")})
        self.assertEqual(status, 200, f"the merge failed: {status} {merged}")
        status, statement = self.call("GET", f"/api/customers/{target['id']}/statement")
        self.assertEqual(status, 200, f"the merged statement failed: {status} {statement}")
        self.assertAlmostEqual(float(statement["closing_balance"]), 500.0, 2,
                               f"200.00 + 300.00 should close at 500.00, the merged card says "
                               f"{float(statement['closing_balance']):.2f}")
        self.assertAlmostEqual(float(statement["unreconciled"]), 0.0, 2,
                               f"the merged statement is unreconciled by {float(statement['unreconciled']):.2f}")
        self.assertEqual(len(statement.get("lines") or []), 2,
                         f"the merged statement should carry both invoices, it carries {len(statement.get('lines') or [])} line(s)")
        status, tb = self.call("GET", "/api/ledger/trial-balance?date_from=2026-12-01&date_to=2026-12-31")
        balances = {a.get("code"): float(a.get("balance") or 0) for a in tb.get("accounts", [])}
        self.assertAlmostEqual(abs(balances.get("1100", 0.0)), 500.0, 2,
                               f"account 1100 (receivables) holds {abs(balances.get('1100', 0.0)):.2f}, expected 500.00")


if __name__ == "__main__":
    unittest.main()
