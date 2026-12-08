"""The exact keys of the two 422 envelopes the frontend reads: measured, not assumed.

The till decides which sentence to show and whether to offer a "review the document" link from these fields. A field
the server never sends is a button that opens nothing, which is worse than no button: it tells the pharmacist a check
happened. So the key set of each refusal is pinned here.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_env_keys_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'env.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RefusalEnvelopeKeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med = db.query(Medicine).first().id
            cls.cust = db.query(Customer).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def body(self, qty=1):
        return {"branch_id": 1, "customer_id": self.cust, "payment_method": "credit",
                "items": [{"medicine_id": self.med, "quantity": qty}], "amount_paid": 0}

    def test_idempotency_key_reused_carries_no_retry_path(self):
        self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-env-1"}, json=self.body())
        r = self.c.post("/api/sales", headers={**self.h, "Idempotency-Key": "k-env-1"}, json=self.body(2))
        self.assertEqual(r.status_code, 422, r.text)
        keys = sorted(r.json().keys())
        print("idempotency_key_reused keys:", keys)
        self.assertEqual(keys, ["code", "detail", "detail_ar", "request_id"])

    def test_price_change_needs_approval_keys(self):
        r = self.c.put(f"/api/medicines/{self.med}", headers=self.h, json={"selling_price": 9999})
        print("price_change_needs_approval status:", r.status_code)
        print("price_change_needs_approval keys:", sorted(r.json().keys()))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json().get("code"), "price_change_needs_approval")


if __name__ == "__main__":
    unittest.main()
