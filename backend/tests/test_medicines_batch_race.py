"""The batch duplicate guard was check-then-insert with no lock and no database constraint: two terminals adding
the same batch at the same moment both passed the check and the stock was counted twice (crew 5 finding)."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_batchrace_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'b.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.exc import IntegrityError  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BatchRace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        seed_database(db)
        cls.branch_id = db.query(User).filter(User.username == "admin").first().branch_id
        first = db.query(Medicine).first()
        cls.mid = first.id
        # The batch helper prices a lot at the medicine's own price: these tests measure the lot number, the
        # duplicate and the branch, and a lot that moves the shelf price is a price change the guard answers
        # (422 price_change_needs_approval) - a setup detail that would drown the behaviour being measured.
        cls.shelf_price = float(first.selling_price or 0)
        db.close()
        cls.c = TestClient(app)
        res = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {res.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def batch(self, number, branch_id=None, expiry="2027-06-01", qty=10):
        return dict(medicine_id=self.mid, branch_id=branch_id or self.branch_id, batch_number=number,
                    expiry_date=expiry, quantity=qty, purchase_price=5, selling_price=self.shelf_price)

    def _row(self, number, branch_id=None, status="active"):
        return MedicineBatch(medicine_id=self.mid, branch_id=branch_id or self.branch_id, batch_number=number,
                             expiry_date=date(2027, 6, 1), quantity=10, initial_quantity=10,
                             purchase_price=5, selling_price=8, status=status)

    def test_two_sessions_past_the_check_cannot_both_insert(self):
        """The old window: both sessions run the duplicate check, see nothing, then both insert."""
        a, b = SessionLocal(), SessionLocal()
        try:
            number = "RACE-1"
            self.assertIsNone(a.query(MedicineBatch.id).filter(
                MedicineBatch.medicine_id == self.mid, MedicineBatch.branch_id == self.branch_id,
                MedicineBatch.batch_number == number, MedicineBatch.status == "active").first())
            self.assertIsNone(b.query(MedicineBatch.id).filter(
                MedicineBatch.medicine_id == self.mid, MedicineBatch.branch_id == self.branch_id,
                MedicineBatch.batch_number == number, MedicineBatch.status == "active").first())

            a.add(self._row(number))
            a.commit()
            b.add(self._row(number))
            with self.assertRaises(IntegrityError):  # the index is what closes the window
                b.commit()
            b.rollback()
        finally:
            a.close()
            b.close()
        check = SessionLocal()
        try:
            self.assertEqual(check.query(MedicineBatch).filter(
                MedicineBatch.batch_number == "RACE-1", MedicineBatch.status == "active").count(), 1)
        finally:
            check.close()

    def test_api_refuses_the_same_active_batch_twice(self):
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("DUP-1")).status_code, 200)
        again = self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("DUP-1"))
        self.assertEqual(again.status_code, 400, again.text)
        self.assertEqual(again.json()["code"], "batch_duplicate")

    def test_api_refuses_the_same_lot_typed_in_another_case(self):
        """'zz-case' and 'ZZ-CASE' are one lot on the box: the second entry must not split its stock into two rows."""
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("ZZ-CASE")).status_code, 200)
        again = self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("zz-case"))
        self.assertEqual((again.status_code, again.json().get("code")), (400, "batch_duplicate"), again.text)

    def test_a_disposed_batch_frees_the_number(self):
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("REUSE-1")).status_code, 200)
        db = SessionLocal()
        try:
            row = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "REUSE-1").first()
            row.status = "disposed"
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("REUSE-1")).status_code, 200)

    def test_the_same_number_in_another_branch_is_allowed(self):
        db = SessionLocal()
        try:
            from app.models import Branch
            other = db.query(Branch).filter(Branch.id != self.branch_id).first()
            other_id = other.id if other else None
        finally:
            db.close()
        if other_id is None:
            self.skipTest("only one branch seeded")
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h, json=self.batch("BR-1")).status_code, 200)
        self.assertEqual(self.c.post("/api/medicines/batches", headers=self.h,
                                     json=self.batch("BR-1", branch_id=other_id)).status_code, 200)

    def test_the_same_barcode_created_twice_is_one_medicine(self):
        body = dict(name_en="Race med", name_ar="صنف", barcode="RACE-BC-1", purchase_price=5, selling_price=8,
                    min_stock=1, dosage_form="Tablet", initial_quantity=0)
        first = self.c.post("/api/medicines", headers=self.h, json=body)
        self.assertIn(first.status_code, (200, 201), first.text)
        second = self.c.post("/api/medicines", headers=self.h, json=body)
        self.assertEqual(second.status_code, 400, second.text)
        self.assertEqual(second.json()["code"], "medicine_barcode_taken")


if __name__ == "__main__":
    unittest.main()
