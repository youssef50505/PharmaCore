"""Performance guards for the transfers-that-travel list: the in-transit read must stay a constant number of
queries as transfer history and line counts grow (no N+1), and the status/created_at index must stay declared.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_trperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'trperf.db').as_posix()}"
os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
os.environ.setdefault("PHARMACORE_ADMIN_PASSWORD", "admin123")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core import clock  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, StockTransfer, StockTransferLine, User  # noqa: E402
from app.models.base import local_now  # noqa: E402
from app.modules.inventory import transit_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TransferPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.admin_id = db.query(User.id).filter(User.username == "admin").first()[0]
            cls.b1, cls.b2 = [b.id for b in db.query(Branch).order_by(Branch.id).limit(2)]
            med = db.query(Medicine).first()
            exp = clock.today() + timedelta(days=365)
            batch = MedicineBatch(medicine_id=med.id, branch_id=cls.b1, batch_number="PERF-B", expiry_date=exp,
                                  quantity=10 ** 9, initial_quantity=10 ** 9, purchase_price=3, selling_price=6,
                                  status="active")
            db.add(batch)
            db.flush()
            # 2,000 closed transfers of history + 50 in transit with 3 lines each
            rows = []
            for i in range(2050):
                rows.append(dict(transfer_number=f"TR-PERF-{i}", from_branch_id=cls.b1, to_branch_id=cls.b2,
                                 medicine_id=med.id, from_batch_id=batch.id, batch_number="PERF-B", expiry_date=exp,
                                 quantity=3, status="in_transit" if i >= 2000 else "completed", notes="",
                                 created_by=cls.admin_id, created_at=local_now() - timedelta(minutes=2050 - i)))
            db.execute(StockTransfer.__table__.insert(), rows)
            db.flush()
            open_ids = [r[0] for r in db.execute(
                __import__("sqlalchemy").text("SELECT id FROM stock_transfers WHERE status='in_transit'"))]
            lines = [dict(transfer_id=tid, from_batch_id=batch.id, batch_number=f"PERF-B-{k}", expiry_date=exp,
                          quantity=1, purchase_price=3, selling_price=6)
                     for tid in open_ids for k in range(3)]
            db.execute(StockTransferLine.__table__.insert(), lines)
            db.commit()
        finally:
            db.close()
        cls.engine = engine

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _count_queries(self, fn):
        n = [0]

        def bump(*_a):
            n[0] += 1

        event.listen(engine, "before_cursor_execute", bump)
        try:
            out = fn()
        finally:
            event.remove(engine, "before_cursor_execute", bump)
        return out, n[0]

    def test_index_declared(self):
        names = {i.name for i in StockTransfer.__table__.indexes}
        self.assertIn("ix_transfers_status_created", names)
        ix = next(i for i in StockTransfer.__table__.indexes if i.name == "ix_transfers_status_created")
        self.assertEqual([c.name for c in ix.columns], ["status", "created_at", "id"])

    def test_list_query_count_is_constant(self):
        """50 open transfers with 3 lines each: the read must not scale with row or line count."""
        db = SessionLocal()
        try:
            admin = db.query(User).get(self.admin_id)
            rows, n = self._count_queries(lambda: transit_service.in_transit(db, admin, 100, 0))
            self.assertEqual(len(rows), 50)
            self.assertTrue(all(len(r["batches"]) == 3 for r in rows))
            # 1 for the current user lookup + 1 joined load for transfers/branches/medicine/lines
            self.assertLessEqual(n, 3, f"in_transit issued {n} queries for 50 transfers with 150 lines")
        finally:
            db.close()

    def test_list_stays_fast_over_history(self):
        """No wall-clock budget: shared CI runners vary too much (a 0.5 s cap flaked at 0.64 s on an
        idle read). The N+1 guard is test_list_query_count_is_constant. This test guards the other way
        the read can slow down as history grows - loading ALL transfers and filtering in Python. That
        rewrite keeps one query (passes the count test) but tracks every historical row in the session.
        A SQL-filtered read tracks at most one page of rows, however long the history gets."""
        db = SessionLocal()
        try:
            admin = db.query(User).get(self.admin_id)
            rows = transit_service.in_transit(db, admin, 100, 0)
            self.assertEqual(len(rows), 50)
            tracked = len(db.identity_map)
            # one page is 50 transfers + 150 lines + 2 branches + 1 medicine + 1 user (~205) even for an
            # ORM-load implementation; a Python filter over history tracks 2,050+ and grows with it
            self.assertLess(tracked, 1000,
                            f"in_transit tracks {tracked} ORM objects; it must filter in SQL, not load history")
        finally:
            db.close()

    def test_list_orders_newest_first_and_only_open(self):
        db = SessionLocal()
        try:
            admin = db.query(User).get(self.admin_id)
            rows = transit_service.in_transit(db, admin, 100, 0)
            self.assertTrue(all(r["status"] == "in_transit" for r in rows))
            stamps = [r["created_at"] for r in rows]
            self.assertEqual(stamps, sorted(stamps, reverse=True))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
