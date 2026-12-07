"""Verified rule: an adjustment writes an adjustment_in movement and a received order writes a purchase movement.

The whole stock movement vocabulary, as the code writes it: sale, refund, purchase,
adjustment_in, transfer_in, transfer_out, stocktake, return_supplier, disposal. There is no
"receipt" type: a received order writes `purchase`, and `received` is the stock ledger's column
for it. Pin that here so nobody adds a tenth spelling."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_movement_"))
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


class VerifiedStockMovement(unittest.TestCase):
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
    def test_an_adjustment_and_a_receipt_write_their_own_movement(self):
        status, adjusted = self.call("POST", "/api/inventory/adjust", {
            "medicine_id": self.mid, "batch_id": self.bat, "branch_id": 1,
            "movement_type": "adjustment_in", "quantity": 5, "reason": "verified"})
        self.assertEqual(status, 200, f"the adjustment failed: {status} {adjusted}")
        status, ledger = self.call("GET", "/api/inventory/stock-ledger?branch_id=1")
        rows = [r for r in (ledger.get("rows") or []) if r.get("medicine_id") == self.mid]
        self.assertTrue(rows, f"the stock ledger shows no row for the medicine: {ledger}")
        self.assertAlmostEqual(float(rows[0].get("adjusted") or 0), 5.0, 2,
                               f"the ledger shows adjusted {rows[0].get('adjusted')}, expected 5")
        status, supplier = self.call("POST", "/api/suppliers",
                                     {"name_en": "VERIFIED Supplier", "name_ar": "مورد", "phone": "01000000004"})
        self.assertEqual(status, 200, f"creating the supplier failed: {status} {supplier}")
        status, order = self.call("POST", "/api/purchases", {
            "supplier_id": supplier["id"],
            "branch_id": 1, "items": [{"medicine_id": self.mid, "quantity_ordered": 10, "unit_cost": 60}]})
        self.assertEqual(status, 200, f"creating the purchase order failed: {status} {order}")
        status, listed = self.call("GET", "/api/purchases")
        rows = listed if isinstance(listed, list) else (listed.get("purchases") or listed.get("items") or [])
        found = [p for p in rows if p.get("id") == order["id"]]
        self.assertTrue(found, f"the new purchase order is not in the list: {listed}")
        item_id = found[0]["items"][0]["id"]
        status, received = self.call("POST", f"/api/purchases/{order['id']}/receive", {
            "items": [{"item_id": item_id, "quantity_received": 10, "batch_number": "VRB1",
                       "expiry_date": "2028-01-01"}]})
        self.assertEqual(status, 200, f"receiving the order failed: {status} {received}")
        status, ledger2 = self.call("GET", "/api/inventory/stock-ledger?branch_id=1")
        rows2 = [r for r in (ledger2.get("rows") or []) if r.get("medicine_id") == self.mid]
        self.assertAlmostEqual(float(rows2[0].get("received") or 0), 10.0, 2,
                               f"the ledger shows received {rows2[0].get('received')}, expected 10")
        from app.models import StockMovement
        with SessionLocal() as db:
            kinds = {row.movement_type for row in db.query(StockMovement).all()}
        self.assertIn("adjustment_in", kinds, f"no adjustment_in movement was written; the ledger holds {sorted(kinds)}")
        # the movement vocabulary has no "receipt": a received order writes "purchase" (the stock ledger's
        # column for it is called `received`), which is the contract this test pins
        self.assertIn("purchase", kinds, f"no purchase movement was written; the ledger holds {sorted(kinds)}")


if __name__ == "__main__":
    unittest.main()
