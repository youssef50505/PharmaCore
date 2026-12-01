"""SQLite engine regression: a pooled connection must never serve a pre-commit snapshot.

Production symptom (desktop / LAN single-file SQLite, WAL): after a process ran for a while, create
endpoints intermittently returned 500 from the post-commit read (ObjectDeletedError: the just-committed
row was invisible to the same connection), retries created duplicates, and once a create returned 200
without its row being readable. Restarting the process cured it. Root cause class: pysqlite's legacy
implicit-begin tracking diverging from the connection's real transaction state, freezing a pooled
connection on an old WAL snapshot. Fix: a driver-level ROLLBACK at pool checkout, so no pooled
connection can carry a stale snapshot into a new request. (isolation_level=None was tried first:
the dialect's do_begin is a no-op, so explicit BEGIN was needed, and explicit BEGIN deadlocks
concurrent read-then-write sessions that legacy mode leaves untransacted.)

These tests pin the checkout reset and stress read-your-commit across pooled connections and threads.
"""
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ryc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ryc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import event  # noqa: E402

from app.core import database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine, reset_sqlite_snapshot_on_checkout  # noqa: E402
from app.models import StockCount, User  # noqa: E402
from app.modules.inventory import count_service as svc  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


@unittest.skipUnless(_dbm.IS_SQLITE, "sqlite-specific: the checkout reset is only attached to sqlite engines")
class SqliteDriverConfig(unittest.TestCase):
    def test_pool_checkout_rolls_back_any_stale_snapshot(self):
        # The reset must be wired to the live engine's checkout event.
        self.assertTrue(event.contains(engine, "checkout", reset_sqlite_snapshot_on_checkout))


@unittest.skipUnless(_dbm.IS_SQLITE, "sqlite-specific: stresses the sqlite pooled-connection incident class")
class ReadYourCommitUnderLoad(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    def setUp(self):
        db = SessionLocal()
        try:
            self.user = db.query(User).filter(User.username == "admin").first()
            self.user_id = self.user.id
        finally:
            db.close()

    def _create_and_read_back(self, rounds, errors):
        for i in range(rounds):
            head = None
            db = SessionLocal()
            try:
                user = db.query(User).get(self.user_id)
                head = svc.create_count(db, user, None, f"ryc-{threading.get_ident()}-{i}")
                # read-your-commit on the same pooled connection, the call that 500'd in production:
                again = db.get(StockCount, head["id"])
                if again is None:
                    errors.append(f"same-session read missed committed count {head['id']}")
            except Exception as exc:  # noqa: BLE001 - record, then assert all at once
                errors.append(f"{type(exc).__name__}: {exc}")
            finally:
                db.close()
            fresh = SessionLocal()
            try:
                if head is not None and fresh.get(StockCount, head["id"]) is None:
                    errors.append(f"fresh-session read missed committed count {head['id']}")
            finally:
                fresh.close()

    def test_concurrent_creates_are_visible_the_moment_they_commit(self):
        errors = []
        threads = [threading.Thread(target=self._create_and_read_back, args=(8, errors)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(120)
        self.assertFalse(errors, "\n".join(errors[:10]))


if __name__ == "__main__":
    unittest.main()
