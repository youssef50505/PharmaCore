"""Stock ADDS must be computed in SQL, not on a cached ORM object: a sale or receipt committed on another
worker between the transaction's read and its write-back must never be overwritten with a stale absolute
number. Covers the three add paths that still wrote absolute values: the transfer destination pour, the
CSV opening-stock import onto an existing lot, and the catalog-import executor's lot add.
The fix is a SQL-side `quantity = quantity + n` at each site; these tests preload a stale batch into the
session's identity map, change it from another session, then run the operation - the fresh row must drive
the result. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_addrace_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'addrace.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, CatalogImportRun, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.catalog import medicines_service  # noqa: E402
from app.modules.catalog.importing import executor  # noqa: E402
from app.modules.inventory import branch_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.schemas.catalog_inventory import StockTransferCreate  # noqa: E402

EXPIRY = clock.today() + timedelta(days=365)


class StockAddRace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branches = [b.id for b in db.query(Branch).order_by(Branch.id).all()]
            assert len(cls.branches) >= 2, "the seed must create two branches for the transfer test"
        finally:
            db.close()
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk_med(self):
        type(self).n += 1
        db = SessionLocal()
        try:
            m = Medicine(name_en=f"AddRace {self.n}", name_ar=f"دواء {self.n}", barcode=f"ADDRACE-{self.n}",
                         category="x", dosage_form="Tablet", purchase_price=10.0, selling_price=20.0, min_stock=1)
            db.add(m)
            db.commit()
            return m.id
        finally:
            db.close()

    def mk_batch(self, med_id, branch_id, qty, number="L1"):
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=med_id, branch_id=branch_id, batch_number=number, expiry_date=EXPIRY,
                              quantity=qty, initial_quantity=qty, purchase_price=10.0, selling_price=20.0, status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def other_worker_sets(self, bid, qty):
        """Another worker commits a stock change after our session already read the batch."""
        db = SessionLocal()
        try:
            db.execute(update(MedicineBatch).where(MedicineBatch.id == bid).values(quantity=qty))
            db.commit()
        finally:
            db.close()

    def session_with_stale_batch(self, bid):
        s1 = SessionLocal()
        batch = s1.get(MedicineBatch, bid)  # the operating transaction's early read, now stale after other_worker_sets
        admin = s1.query(User).filter(User.username == "admin").first()
        # the identity map is WEAK: without a strong reference the stale object is garbage-collected and the
        # next query silently loads the fresh row, hiding the race these tests exist to pin
        s1._stale_batch = batch
        return s1, admin

    def row(self, bid):
        db = SessionLocal()
        try:
            return db.get(MedicineBatch, bid).quantity
        finally:
            db.close()

    def test_transfer_destination_pour_adds_to_the_fresh_row(self):
        med_id = self.mk_med()
        self.mk_batch(med_id, self.branches[0], 10)
        dest = self.mk_batch(med_id, self.branches[1], 4)
        s1, admin = self.session_with_stale_batch(dest)  # cached 4
        self.other_worker_sets(dest, 1)  # the destination branch sold 3 meanwhile
        payload = StockTransferCreate(from_branch_id=self.branches[0], to_branch_id=self.branches[1],
                                      medicine_id=med_id, quantity=5)
        try:
            branch_service.create_stock_transfer(s1, admin, payload)
            s1.commit()
        finally:
            s1.close()
        self.assertEqual(self.row(dest), 6)  # 1 + 5, not 4 + 5 = 9

    def test_csv_import_adds_opening_stock_to_the_fresh_row(self):
        med_id = self.mk_med()
        bid = self.mk_batch(med_id, self.branches[0], 7, number="LOT-CSV")
        s1, admin = self.session_with_stale_batch(bid)  # cached 7
        self.other_worker_sets(bid, 2)  # the till sold 5 meanwhile
        csv = f"barcode,name_en,quantity,expiry_date,batch_number\nADDRACE-{self.n},AddRace {self.n},3,{EXPIRY.isoformat()},LOT-CSV\n".encode()
        try:
            medicines_service.import_medicines_csv(s1, admin, csv, add_stock_to_existing=True)
            s1.commit()
        finally:
            s1.close()
        self.assertEqual(self.row(bid), 5)  # 2 + 3, not 7 + 3 = 10

    def test_catalog_import_executor_adds_to_the_fresh_row(self):
        med_id = self.mk_med()
        bid = self.mk_batch(med_id, self.branches[0], 7, number="LOT-EX")
        s1, admin = self.session_with_stale_batch(bid)  # cached 7
        self.other_worker_sets(bid, 2)  # the till sold 5 meanwhile
        db = SessionLocal()
        try:
            run = CatalogImportRun(kind="catalog", filename="r.xlsx", file_sha256="x" * 64)
            db.add(run)
            db.commit()
            run_id = run.id
        finally:
            db.close()
        med = s1.get(Medicine, med_id)
        s1._stale_med = med
        lots = [{"quantity": 3, "expiry_date": EXPIRY, "batch_number": "LOT-EX"}]
        try:
            executor._write_lots(s1, med, lots, self.branches[0], type("R", (), {"id": run_id})(), admin.id)
            s1.commit()
        finally:
            s1.close()
        self.assertEqual(self.row(bid), 5)  # 2 + 3, not 7 + 3 = 10


if __name__ == "__main__":
    unittest.main()
