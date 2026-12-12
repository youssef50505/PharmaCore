"""Verified rule: the stock screen and the ledger's 1200 account are two numbers for one shelf, and they must tie.

`valuation_summary` (the inventory screen) sums `(quantity + loose/box) * purchase_price` over live batches; the ledger
books 1200 on receipt, COGS on sale, a credit on a supplier return and a disposal loss. Two independent paths over the
same goods is the shape that drifts, so this pins the tie through the three movements that change stock: receive,
return to the supplier, and dispose.

The missing reconciliation is pinned as an expected failure named after #2078: nothing in the data-integrity report
compares 1200 with the batches, which is how a seeded shop ends up showing a negative inventory asset and
`balanced: true` at the same time.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_inventory_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'i.db').as_posix()}"
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "verified-client")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "verified-secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "verified-key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402
from support import move_calendar  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.models import Medicine  # noqa: E402

TODAY = date(2026, 11, 10)


class VerifiedInventoryValuation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        move_calendar(TODAY)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        before = {key: os.environ.get(key) for key in ("PHARMACORE_DEMO_DATA", "PHARMACORE_ADMIN_PASSWORD")}
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "admin12345"
        try:
            with SessionLocal() as db:
                seed_database(db)
                medicine = Medicine(name_en="INV-MED", name_ar="د", barcode="6221031000153",
                                    purchase_price=100, selling_price=200, min_stock=0)
                db.add(medicine)
                db.flush()
                self.medicine = medicine.id
                db.commit()
        finally:
            for key, value in before.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        login = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin12345"})
        self.assertEqual(login.status_code, 200, f"the owner login failed: {login.status_code} {login.text}")
        self.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        status, opened = self.call("POST", "/api/shifts/open", {"branch_id": 1, "opening_cash": 0})
        self.assertEqual(status, 200, f"opening the shift failed: {status} {opened}")
        status, supplier = self.call("POST", "/api/suppliers", {
            "name_en": "VERIFIED Inv Supplier", "name_ar": "مورد", "phone": "01000000311"})
        self.assertEqual(status, 200, f"creating the supplier failed: {status} {supplier}")
        self.supplier = supplier["id"]

    def call(self, method, path, body=None):
        r = self.client.request(method, path, json=body, headers=self.h)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def receive(self, quantity=10, unit_cost=100.0, batch_number="IB1"):
        status, po = self.call("POST", "/api/purchases", {
            "supplier_id": self.supplier, "branch_id": 1, "tax_amount": 0.0,
            "items": [{"medicine_id": self.medicine, "quantity_ordered": quantity, "unit_cost": unit_cost}]})
        self.assertEqual(status, 200, f"creating the purchase order failed: {status} {po}")
        with SessionLocal() as db:
            item_id = db.execute(text(f"SELECT id FROM purchase_order_items WHERE purchase_order_id={po['id']}")).scalar()
        status, received = self.call("POST", f"/api/purchases/{po['id']}/receive", {
            "items": [{"item_id": item_id, "quantity_received": quantity,
                       "batch_number": batch_number, "expiry_date": "2028-01-01"}]})
        self.assertEqual(status, 200, f"receiving the purchase order failed: {status} {received}")
        with SessionLocal() as db:
            return db.execute(text(f"SELECT id FROM medicine_batches WHERE batch_number='{batch_number}'")).scalar()

    def screen_value(self):
        status, overview = self.call("GET", "/api/inventory/overview")
        self.assertEqual(status, 200, f"reading the inventory overview failed: {status} {overview}")
        valuation = overview.get("valuation") or {}
        self.assertIn("cost_value", valuation, f"the overview returned no cost_value: {valuation}")
        return round(float(valuation["cost_value"]), 2)

    def ledger_value(self):
        status, sheet = self.call("GET", f"/api/ledger/balance-sheet?as_of={TODAY}")
        self.assertEqual(status, 200, f"reading the balance sheet failed: {status} {sheet}")
        row = next((a for a in (sheet.get("assets") or []) if str(a.get("code")) == "1200"), None)
        self.assertIsNotNone(row, f"the balance sheet has no 1200 row: {sheet.get('assets')}")
        return round(float(row["amount"]), 2)

    # ---------------------------------------------------------------- the rules
    def test_the_screen_and_the_ledger_tie_through_receive_return_and_dispose(self):
        batch = self.receive(10, 100.0)
        self.assertEqual((self.screen_value(), self.ledger_value()), (1000.00, 1000.00),
                         f"after receiving 10 boxes at 100.00: screen {self.screen_value()}, ledger {self.ledger_value()}")
        status, ret = self.call("POST", f"/api/suppliers/{self.supplier}/returns", {
            "batch_id": batch, "quantity": 2, "unit": "box", "reason": "مرتجع للمورد"})
        self.assertEqual(status, 200, f"the supplier return failed: {status} {ret}")
        self.assertEqual((self.screen_value(), self.ledger_value()), (800.00, 800.00),
                         f"after returning 2 boxes to the supplier: screen {self.screen_value()}, ledger {self.ledger_value()}")
        status, disposed = self.call("POST", f"/api/expirations/{batch}/action?action=dispose&reason=expired")
        self.assertEqual(status, 200, f"disposing the batch failed: {status} {disposed}")
        self.assertEqual((self.screen_value(), self.ledger_value()), (0.00, 0.00),
                         f"after disposing the batch: screen {self.screen_value()}, ledger {self.ledger_value()}")

    @unittest.expectedFailure
    def test_2078_data_integrity_compares_the_inventory_account_with_the_batches(self):
        """#2078: no integrity check reconciles 1200 with `quantity * purchase_price`, so a negative asset passes."""
        self.receive(10, 100.0)
        status, report = self.call("GET", "/api/admin/data-integrity")
        self.assertEqual(status, 200, f"reading the integrity report failed: {status} {report}")
        keys = {str(c.get("key") or "") for c in (report.get("checks") or report.get("results") or [])}
        matching = [k for k in keys if "inventory" in k or "stock_value" in k]
        self.assertTrue(matching,
                        f"#2078: the integrity report has no check comparing 1200 with the batches; keys: {sorted(keys)}")


if __name__ == "__main__":
    unittest.main()
