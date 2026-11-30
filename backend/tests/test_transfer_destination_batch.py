"""A stock transfer must not pour units into a closed (disposed/returned/expired) batch at the destination,
or into a same-numbered batch with a different expiry date."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_trdest_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'trdest.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransferDestinationBatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branches = db.query(Branch).order_by(Branch.id).all()
            cls.src, cls.dst = branches[0].id, branches[1].id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _setup(self, barcode, dest_status, dest_expiry_shift=0):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=1, selling_price=2, min_stock=1)
            db.add(m)
            db.flush()
            exp = clock.today() + timedelta(days=200)
            mk = lambda br, qty, e, st: MedicineBatch(  # noqa: E731
                medicine_id=m.id, branch_id=br, batch_number="LOT1", expiry_date=e, quantity=qty,
                initial_quantity=max(qty, 1), purchase_price=1, selling_price=2, status=st)
            src = mk(self.src, 10, exp, "active")
            dst = mk(self.dst, 0, exp + timedelta(days=dest_expiry_shift), dest_status)
            db.add_all([src, dst])
            db.commit()
            return m.id, dst.id
        finally:
            db.close()

    def transfer(self, mid, qty=4):
        return self.c.post("/api/branches/transfers", headers=self.h,
                           json={"from_branch_id": self.src, "to_branch_id": self.dst, "medicine_id": mid, "quantity": qty})

    def dest_batches(self, mid):
        db = SessionLocal()
        try:
            return [(b.id, b.status, b.quantity) for b in db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == mid, MedicineBatch.branch_id == self.dst).order_by(MedicineBatch.id)]
        finally:
            db.close()

    def test_disposed_destination_batch_is_left_alone(self):
        mid, dst_id = self._setup("TRD-1", "disposed")
        self.assertEqual(self.transfer(mid).status_code, 200)
        rows = self.dest_batches(mid)
        self.assertEqual(rows[0], (dst_id, "disposed", 0))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1:], ("active", 4))

    def test_different_expiry_makes_a_new_batch(self):
        mid, dst_id = self._setup("TRD-2", "active", dest_expiry_shift=30)
        self.assertEqual(self.transfer(mid).status_code, 200)
        rows = self.dest_batches(mid)
        self.assertEqual(rows[0], (dst_id, "active", 0))
        self.assertEqual(rows[1][1:], ("active", 4))

    def test_same_active_batch_is_topped_up(self):
        mid, dst_id = self._setup("TRD-3", "active")
        self.assertEqual(self.transfer(mid).status_code, 200)
        self.assertEqual(self.dest_batches(mid), [(dst_id, "active", 4)])


if __name__ == "__main__":
    unittest.main()
