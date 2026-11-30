"""A sale Idempotency-Key replays only for the person and branch that made it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_saleidem_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'saleidem.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SaleIdempotencyOwnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, who, key):
        return self.c.post("/api/sales", headers={**self.h[who], "Idempotency-Key": key},
                           json={"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000})

    def count(self):
        with SessionLocal() as db:
            return db.query(Sale).count()

    def test_same_user_retry_replays_and_another_user_is_refused(self):
        first = self.sale("admin", "key-owner-1")
        self.assertEqual(first.status_code, 200, first.text)
        n = self.count()
        again = self.sale("admin", "key-owner-1")
        self.assertEqual((again.status_code, again.json()["id"]), (200, first.json()["id"]))
        other = self.sale("pharmacist", "key-owner-1")
        self.assertEqual((other.status_code, other.json().get("code")), (422, "idempotency_key_reused"), other.text)
        self.assertEqual(self.count(), n)

    def test_same_key_with_another_cart_is_refused_not_replayed(self):
        first = self.sale("admin", "key-cart-1")
        self.assertEqual(first.status_code, 200, first.text)
        n = self.count()
        other_cart = self.c.post("/api/sales", headers={**self.h["admin"], "Idempotency-Key": "key-cart-1"},
                                 json={"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 2}],
                                       "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual((other_cart.status_code, other_cart.json().get("code")), (422, "idempotency_key_reused"), other_cart.text)
        self.assertEqual(self.count(), n)  # the second cart never became a sale
        # the exact same cart still replays
        again = self.sale("admin", "key-cart-1")
        self.assertEqual((again.status_code, again.json()["id"]), (200, first.json()["id"]))

    def test_losing_a_key_race_replays_the_saved_sale(self):
        first = self.sale("admin", "key-race-1")
        self.assertEqual(first.status_code, 200, first.text)
        # simulate the lookup missing the row (another worker committed it a moment later) and the insert hitting the unique key
        from app.modules.pos import sales_service
        real = sales_service._sale_by_idempotency_key
        calls = {"n": 0}

        def lookup(db, key):
            calls["n"] += 1
            return None if calls["n"] == 1 else real(db, key)

        with mock.patch.object(sales_service, "_sale_by_idempotency_key", side_effect=lookup):
            r = self.sale("admin", "key-race-1")
        self.assertEqual((r.status_code, r.json()["id"]), (200, first.json()["id"]), r.text)


if __name__ == "__main__":
    unittest.main()
