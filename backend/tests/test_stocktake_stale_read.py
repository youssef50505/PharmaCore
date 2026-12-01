"""apply_stocktake's FOR UPDATE read must be authoritative even when the batch is already in the session's
identity map: a caller that read the batch earlier (the count flow's approval check touches l.batch) must not
have the drift rule computed from the stale cached row, or a sale committed in between is silently overwritten.
The fix is populate_existing on the locked read, the documented pattern from allocate_fefo_batches.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stale_"))
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'stale.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.inventory import stock_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.schemas.catalog_inventory import StocktakeItemIn  # noqa: E402


class StocktakeStaleRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch.id).first()[0]
            m = Medicine(name_en="StaleRead", name_ar="دواء", barcode="STALE-READ-1", category="c",
                         dosage_form="Tablet", purchase_price=5, selling_price=10, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=cls.branch_id, batch_number="L",
                              expiry_date=clock.today() + timedelta(days=90), quantity=100, initial_quantity=100,
                              purchase_price=5, selling_price=10, status="active")
            db.add(b)
            db.commit()
            cls.batch_id = b.id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_locked_read_drives_the_drift_rule_not_the_cached_row(self):
        s1 = SessionLocal()
        admin = s1.query(User).filter(User.username == "admin").first()
        # the operating transaction's early read (e.g. the approval check's l.batch), held strongly because
        # the identity map is WEAK: without a strong reference the stale object is garbage-collected and the
        # next query silently loads the fresh row, hiding the race this test exists to pin
        s1._stale_batch = s1.get(MedicineBatch, self.batch_id)  # cached 100

        s2 = SessionLocal()  # a POS sale commits 5 units before the apply's locked read
        try:
            s2.execute(update(MedicineBatch).where(MedicineBatch.id == self.batch_id).values(quantity=95))
            s2.commit()
        finally:
            s2.close()

        # the shelf count was 98 against a system snapshot of 100; the sale must survive: 98 + 95 - 100 = 93
        items = [StocktakeItemIn(batch_id=self.batch_id, physical_quantity=98, expected_quantity=100, reason="t")]
        try:
            stock_service.apply_stocktake(items=items, db=s1, current_user=admin)
            s1.commit()
        finally:
            s1.close()

        db = SessionLocal()
        try:
            self.assertEqual(db.get(MedicineBatch, self.batch_id).quantity, 93)  # buggy: 98 (the 5 sold units lost)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
