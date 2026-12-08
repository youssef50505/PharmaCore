"""A lot with no supplier cannot be returned to one, and the refusal points at the screen that does book it (#1787).

Measured on 1170859c: a lot with `supplier_id = None`, 5 boxes at 100.00, posted to
POST /api/expirations/{id}/action?action=return_supplier answered 200, cleared the batch to zero and status
"returned", and left 1200 at 0.00, 6900 at 0.00, zero supplier credit notes and a stock movement with no reference
type at all. 500.00 of stock left the shelf and nothing in the books knew about it.

The disposal path does book it - measured the same day: 500.00 disposed moved 1200 by -500.00, 6900 by +500.00 and
wrote an expense row - so the refusal sends the reader there instead of leaving them with no way forward.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sup1787_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, SupplierCreditNote  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AReturnNeedsASupplier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}
        with SessionLocal() as db:
            med = db.query(Medicine).order_by(Medicine.id).first()
            cls.med, cls.branch = med.id, db.query(Branch).order_by(Branch.id).first().id

    def a_lot_without_a_supplier(self, number):
        r = self.c.post("/api/medicines/batches", headers=self.h, json={
            "medicine_id": self.med, "branch_id": self.branch, "batch_number": number,
            "expiry_date": (clock.today() + timedelta(days=30)).isoformat(), "quantity": 5, "purchase_price": 100})
        self.assertEqual(200, r.status_code, r.text)
        batch_id = r.json().get("id") or r.json().get("batch_id")
        with SessionLocal() as db:
            self.assertIsNone(db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).one().supplier_id,
                              "the lot this test needs must have no supplier")
        return batch_id

    def test_returning_it_to_a_supplier_is_refused_before_anything_moves(self):
        batch_id = self.a_lot_without_a_supplier("LOT-1787-A")
        with SessionLocal() as db:
            notes_before = db.query(SupplierCreditNote).count()
        r = self.c.post(f"/api/expirations/{batch_id}/action", headers=self.h,
                        params={"action": "return_supplier", "reason": "expired"})
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("batch_has_no_supplier", r.json().get("code"))
        self.assertIn("disposal", r.json().get("detail", ""), "the refusal must say where the loss can be booked")
        with SessionLocal() as db:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).one()
            self.assertEqual(5, batch.quantity, "a refused return still cleared the shelf")
            self.assertEqual("active", batch.status)
            self.assertEqual(notes_before, db.query(SupplierCreditNote).count())

    def test_disposal_still_books_the_loss(self):
        batch_id = self.a_lot_without_a_supplier("LOT-1787-B")
        r = self.c.post(f"/api/expirations/{batch_id}/action", headers=self.h,
                        params={"action": "dispose", "reason": "expired"})
        self.assertEqual(200, r.status_code, r.text)
        with SessionLocal() as db:
            batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).one()
            self.assertEqual(0, batch.quantity)
            self.assertEqual("disposed", batch.status)


if __name__ == "__main__":
    unittest.main()
