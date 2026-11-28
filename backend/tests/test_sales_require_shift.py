"""A POS sale is only valid while its branch has an open drawer shift."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shift_required_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'shift_required.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SaleRequiresOpenShiftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            cls.branch_id = admin.branch_id
            batch = (
                db.query(MedicineBatch)
                .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                .filter(
                    MedicineBatch.branch_id == cls.branch_id,
                    MedicineBatch.status == "active",
                    MedicineBatch.quantity > 5,
                    MedicineBatch.expiry_date > clock.today(),
                    Medicine.requires_prescription == False,  # noqa: E712
                )
                .first()
            )
            assert batch is not None, "seed must include a sellable medicine batch"
            cls.medicine_id = batch.medicine_id
            cls.batch_id = batch.id
        finally:
            db.close()

        cls.client = TestClient(app)
        login = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert login.status_code == 200, login.text
        cls.headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale_body(self):
        return {
            "branch_id": self.branch_id,
            "items": [{"medicine_id": self.medicine_id, "quantity": 1, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        }

    def test_sale_requires_open_shift_and_preserves_idempotent_retries(self):
        db = SessionLocal()
        try:
            before_count = db.query(Sale).count()
            before_stock = db.query(MedicineBatch).filter(MedicineBatch.id == self.batch_id).first().quantity
        finally:
            db.close()

        refused = self.client.post("/api/sales", json=self.sale_body(), headers=self.headers)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json()["code"], "shift_required")

        db = SessionLocal()
        try:
            self.assertEqual(db.query(Sale).count(), before_count)
            self.assertEqual(db.query(MedicineBatch).filter(MedicineBatch.id == self.batch_id).first().quantity, before_stock)
        finally:
            db.close()

        opened = self.client.post(
            "/api/shifts/open",
            json={"branch_id": self.branch_id, "opening_cash": 0},
            headers=self.headers,
        )
        self.assertEqual(opened.status_code, 200, opened.text)

        sale_headers = {**self.headers, "Idempotency-Key": "shift-required-regression-001"}
        sold = self.client.post("/api/sales", json=self.sale_body(), headers=sale_headers)
        self.assertEqual(sold.status_code, 200, sold.text)
        sale_id = sold.json()["id"]
        # Work-session attribution is optional outside shared-device mode; the shift is separate.
        self.assertIsNone(sold.json()["session_id"])

        current = self.client.get(
            f"/api/shifts/current?branch_id={self.branch_id}",
            headers=self.headers,
        )
        self.assertEqual(current.status_code, 200, current.text)
        shift = current.json()["shift"]
        expected = shift["figures"]["expected_cash"]
        closed = self.client.post(
            f"/api/shifts/{shift['id']}/close",
            json={"counted_cash": expected, "difference_reason": ""},
            headers=self.headers,
        )
        self.assertEqual(closed.status_code, 200, closed.text)

        # A retry of the same request is safe even though the shift has since closed.
        replay = self.client.post("/api/sales", json=self.sale_body(), headers=sale_headers)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["id"], sale_id)

        refused_after_close = self.client.post(
            "/api/sales",
            json=self.sale_body(),
            headers={**self.headers, "Idempotency-Key": "shift-required-regression-002"},
        )
        self.assertEqual(refused_after_close.status_code, 409, refused_after_close.text)
        self.assertEqual(refused_after_close.json()["code"], "shift_required")


if __name__ == "__main__":
    unittest.main()
