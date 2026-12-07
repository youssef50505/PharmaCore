"""Verified rule: the input VAT is the supplier invoice's, entered on the order, and follows the goods received (tax x received / ordered); the return nets it and account 2100 agrees."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_purchasevat_"))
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


class VerifiedPurchaseVat(unittest.TestCase):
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
    def vat(self):
        status, report = self.call("GET", "/api/reports/vat?month=2026-12")
        self.assertEqual(status, 200, f"the VAT return failed: {status} {report}")
        return report

    def vat_account(self):
        status, tb = self.call("GET", "/api/ledger/trial-balance?date_from=2026-12-01&date_to=2026-12-31")
        self.assertEqual(status, 200, f"the trial balance failed: {status} {tb}")
        for account in tb.get("accounts", []):
            if account.get("code") == "2100":
                return round(abs(float(account.get("balance") or 0)), 2)
        return 0.0

    def receive(self, order_id, quantity):
        status, listed = self.call("GET", "/api/purchases")
        rows = listed if isinstance(listed, list) else (listed.get("purchases") or listed.get("items") or [])
        found = [p for p in rows if p.get("id") == order_id]
        self.assertTrue(found, f"the purchase order {order_id} is not in the list: {listed}")
        item_id = found[0]["items"][0]["id"]
        return self.call("POST", f"/api/purchases/{order_id}/receive", {
            "items": [{"item_id": item_id, "quantity_received": quantity, "batch_number": f"VV{quantity}",
                       "expiry_date": "2028-01-01"}]})

    def test_input_vat_follows_the_goods_received_at_the_invoice_share(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        self.sale()
        status, supplier = self.call("POST", "/api/suppliers",
                                     {"name_en": "VERIFIED Supplier", "name_ar": "مورد", "phone": "01000000022"})
        self.assertEqual(status, 200, f"creating the supplier failed: {status} {supplier}")
        # the supplier invoice: 10 units at 60.00 net with 84.00 of VAT on top, entered on the order
        status, order = self.call("POST", "/api/purchases", {
            "supplier_id": supplier["id"], "branch_id": 1, "tax_amount": 84,
            "items": [{"medicine_id": self.mid, "quantity_ordered": 10, "unit_cost": 60}]})
        self.assertEqual(status, 200, f"the purchase order failed: {status} {order}")
        status, half = self.receive(order["id"], 5)
        self.assertEqual(status, 200, f"receiving half the order failed: {status} {half}")
        report = self.vat()
        self.assertAlmostEqual(float(report["input_vat"]), 42.0, 2,
                               f"half the goods received should carry half the invoice's 84.00 of input VAT, the return "
                               f"says {float(report['input_vat']):.2f}")
        self.assertAlmostEqual(float(report["net_vat_payable"]), -14.0, 2,
                               f"28.00 output less 42.00 input is -14.00 refundable, the return says "
                               f"{float(report['net_vat_payable']):.2f}")
        self.assertAlmostEqual(self.vat_account(), 14.0, 2,
                               f"account 2100 holds {self.vat_account():.2f}, expected the 14.00 the return carries")
        status, rest = self.receive(order["id"], 5)
        self.assertEqual(status, 200, f"receiving the rest failed: {status} {rest}")
        report = self.vat()
        self.assertAlmostEqual(float(report["input_vat"]), 84.0, 2,
                               f"the whole order received carries its whole 84.00 of input VAT, the return says "
                               f"{float(report['input_vat']):.2f}")
        self.assertAlmostEqual(float(report["net_vat_payable"]), -56.0, 2,
                               f"28.00 output less 84.00 input is -56.00 refundable, the return says "
                               f"{float(report['net_vat_payable']):.2f}")
        self.assertAlmostEqual(self.vat_account(), 56.0, 2,
                               f"account 2100 holds {self.vat_account():.2f}, expected 56.00")



if __name__ == "__main__":
    unittest.main()
