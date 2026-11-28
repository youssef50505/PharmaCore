"""Stock allocation must read batch rows AFTER it holds the row lock (PostgreSQL, several workers).

A sale first loads the medicine and its batches for the stock check, then locks the batch rows to allocate.
Without populate_existing() SQLAlchemy keeps the first (stale) quantity for already loaded rows, so another
terminal's sale committed in between is overwritten: stock reappears and the pharmacy oversells.
Runs when PHARMACORE_TEST_PG points at a scratch PostgreSQL (same convention as the other PG tests).
"""
import os
import sys
import tempfile
import unittest
import uuid
from datetime import timedelta
from pathlib import Path

os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(tempfile.mkdtemp(prefix='pc_fefo_')) / 'f.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.shared.services import allocate_fefo_batches, allocate_fefo_tablets, deduct_tablets  # noqa: E402


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class StaleBatchReadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        br = Branch(name_en="Stale B", name_ar="فرع", code="ST-" + uuid.uuid4().hex[:8], is_active=True)
        db.add(br)
        db.flush()
        med = Medicine(name_en="Stale Med", name_ar="دواء", barcode="ST-" + uuid.uuid4().hex[:8], purchase_price=1, selling_price=2,
                       strips_per_box=2, tablets_per_strip=10, is_active=True)
        db.add(med)
        db.flush()
        batch = MedicineBatch(medicine_id=med.id, branch_id=br.id, batch_number="STALE", expiry_date=clock.today() + timedelta(days=400),
                              quantity=5, initial_quantity=5, purchase_price=1, status="active")
        db.add(batch)
        db.commit()
        cls.med_id, cls.branch_id, cls.batch_id = med.id, br.id, batch.id
        db.close()

    def _other_terminal_sells(self, tablets):
        other = SessionLocal()
        try:
            b = other.get(MedicineBatch, self.batch_id)
            m = other.get(Medicine, self.med_id)
            deduct_tablets(b, tablets, m.strips_per_box * m.tablets_per_strip)
            other.commit()
        finally:
            other.close()

    def test_tablet_allocation_sees_a_sale_committed_after_the_first_read(self):
        db = SessionLocal()
        try:
            med = db.get(Medicine, self.med_id)
            stale = db.get(MedicineBatch, self.batch_id)
            before = stale.quantity * 20 + (stale.loose_units or 0)  # the stock check read this
            self._other_terminal_sells(7)
            alloc = allocate_fefo_tablets(db, med, self.branch_id, 1)
            fresh = alloc[0][0]
            self.assertEqual(fresh.quantity * 20 + (fresh.loose_units or 0), before - 7)
        finally:
            db.close()

    def test_box_allocation_sees_a_sale_committed_after_the_first_read(self):
        db = SessionLocal()
        try:
            q0 = db.get(MedicineBatch, self.batch_id).quantity
            other = SessionLocal()
            try:
                other.query(MedicineBatch).filter(MedicineBatch.id == self.batch_id).update({"quantity": q0 - 1})
                other.commit()
            finally:
                other.close()
            alloc = allocate_fefo_batches(db, self.med_id, self.branch_id, 1)
            self.assertEqual(alloc[0][0].quantity, q0 - 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
