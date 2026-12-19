"""Verified rule: the e-invoice refuses to build an incomplete document, and the uuid never moves between builds."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_verified_einvoice_"))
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


class VerifiedEinvoice(unittest.TestCase):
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
    def test_an_incomplete_document_is_refused_and_the_uuid_never_moves(self):
        self.call("PUT", "/api/settings", {"settings": {"tax_rate": "14"}})
        sale = self.sale()
        status, payload = self.call("GET", f"/api/einvoice/sales/{sale['id']}/payload")
        self.assertEqual(status, 200, f"building the payload failed: {status} {payload}")
        self.assertFalse(payload["ready"], f"the payload is ready with no ETA settings at all: {payload.get('problems')}")
        self.assertTrue(any("tax_number" in problem for problem in payload["problems"]),
                        f"the refusal does not name the missing tax number: {payload.get('problems')}")
        self.call("PUT", "/api/settings", {"settings": {
            "tax_number": "123456789", "pharmacy_name_en": "VERIFIED Pharmacy", "pharmacy_name_ar": "صيدلية",
            "eta_enabled": "true", "eta_rin": "123456789", "eta_pos_serial": "POS-V1", "eta_branch_code": "1",
            "eta_branch_governorate": "IS", "eta_branch_region_city": "Ismailia", "eta_branch_building": "12",
            "eta_branch_postal_code": "41511", "eta_branch_street": "Test st", "eta_activity_code": "47733"}})
        status, first = self.call("GET", f"/api/einvoice/sales/{sale['id']}/payload")
        self.assertEqual(status, 200, f"building the payload failed: {status} {first}")
        self.assertTrue(first["ready"], f"the payload is still not ready after the settings: {first.get('problems')}")
        uuid = (first.get("payload") or {}).get("header", {}).get("uuid")
        self.assertTrue(uuid, f"the ready payload carries no header.uuid: {list((first.get('payload') or {}).keys())}")
        self.assertEqual(len(uuid), 64, f"the uuid is {len(uuid)} characters, expected 64: {uuid}")
        status, second = self.call("GET", f"/api/einvoice/sales/{sale['id']}/payload")
        uuid_again = (second.get("payload") or {}).get("header", {}).get("uuid")
        self.assertEqual(uuid_again, uuid, f"the uuid changed between two builds: {uuid} -> {uuid_again}")


if __name__ == "__main__":
    unittest.main()
