"""Line-by-line review of backend/app core modules: regression tests."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_review_core_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.shared import services  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import allowed_origins, app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _med(expiry):
    batch = SimpleNamespace(id=1, branch_id=1, branch=None, batch_number="B1", manufacture_date=None, expiry_date=expiry,
                            quantity=5, initial_quantity=5, purchase_price=1.0, selling_price=2.0, status="active", loose_units=0)
    # A stand-in, not a model: it must mirror every column the serializer reads, because unlike a real Medicine it
    # cannot fail the way a real model would when a field is missing. Adding a serialized field means adding it here.
    return SimpleNamespace(id=1, controlled_class="", tax_treatment="shop", tax_reason_code="shop_default", name_en="x", name_ar="x", brand_name="", active_ingredient="", barcode="1", category="", manufacturer="",
                           dosage_form="", strength="", package_size="", purchase_price=1.0, selling_price=2.0, official_price=None, min_stock=1,
                           storage_requirements="", image_url="", requires_prescription=False, strips_per_box=1, tablets_per_strip=1,
                           is_active=True, batches=[batch])


class ClockTests(unittest.TestCase):
    def test_serialize_medicine_uses_pharmacy_today_not_server_date(self):
        # the pharmacy calendar says 2099-01-01; a batch that expired on 2098-12-31 is not sellable there,
        # whatever the server process thinks the date is
        with mock.patch("app.core.clock.today", return_value=date(2099, 1, 1)):
            out = services.serialize_medicine(_med(date(2098, 12, 31)))
        self.assertEqual(out["available_quantity"], 0)
        self.assertEqual(out["expired_quantity"], 5)


class CorsOnEarlyRefusals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_active_user_mismatch_answer_carries_cors_headers(self):
        origin = allowed_origins[0]
        r = self.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        tok = r.json()["access_token"]
        r = self.c.post("/api/finance/expenses", json={}, headers={"Authorization": f"Bearer {tok}", "X-Active-User-Id": "99999", "Origin": origin})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.headers.get("access-control-allow-origin"), origin)


class NonFiniteNumbers(unittest.TestCase):
    """JSON `Infinity` passes a plain `ge=0` float check; it must never reach money columns."""

    @classmethod
    def setUpClass(cls):
        CorsOnEarlyRefusals.setUpClass.__func__(cls)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": "Bearer " + r.json()["access_token"], "Content-Type": "application/json"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _post(self, path, body, method="POST"):
        return self.c.request(method, path, headers=self.h, content=body)

    def test_infinity_is_refused_with_422(self):
        cases = [
            ("/api/suppliers/payments", '{"supplier_id":1,"amount":Infinity}'),
            ("/api/sales", '{"branch_id":1,"items":[{"medicine_id":1,"quantity":1}],"amount_paid":Infinity}'),
            ("/api/sales", '{"branch_id":1,"items":[{"medicine_id":1,"quantity":1}],"amount_paid":1,"discount_amount":Infinity}'),
            ("/api/medicines", '{"name_en":"a","name_ar":"a","barcode":"zz1","purchase_price":1,"selling_price":Infinity}'),
        ]
        for path, body in cases:
            r = self._post(path, body)
            self.assertEqual(r.status_code, 422, (path, body, r.text[:200]))


if __name__ == "__main__":
    unittest.main()
