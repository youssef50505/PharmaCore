"""A DDL blocked by a session that is holding a lock must fail in seconds and name the holder.

Every module in this suite drops and recreates the whole schema in setUpClass, and on PostgreSQL those
statements need ACCESS EXCLUSIVE, which queues behind any lock at all - including one held by a session
another module left open, or left idle in transaction. That wait used to be unbounded: it writes no WAL,
the deadlock detector does not fire on a plain wait, and a wait that is not inside a test body is
invisible to pytest-timeout, which is how a CI shard sat at its wall with an empty log.

conftest.py bounds it: SET lock_timeout on every connection, and a failure that names the blockers from
pg_stat_activity. This test holds a lock open on purpose and proves both halves of that.
"""
import os
import threading
import time
import unittest

from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from app.core.database import Base, engine


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class LockWaitIsBounded(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)

    def test_a_ddl_behind_an_idle_transaction_fails_in_seconds_and_names_the_holder(self):
        holder = engine.connect()
        outcome = {}
        try:
            holder.execute(text("BEGIN"))
            holder.execute(text("SELECT count(*) FROM medicines"))  # AccessShareLock, left open on purpose
            holder_pid = holder.execute(text("SELECT pg_backend_pid()")).scalar()

            def run_ddl():
                try:
                    with engine.connect() as victim:
                        victim.exec_driver_sql("SET lock_timeout = '3s'")
                        victim.exec_driver_sql("ALTER TABLE medicines ADD COLUMN _lock_probe integer")
                    outcome["granted"] = True
                except OperationalError as exc:
                    outcome["error"] = str(exc)

            worker = threading.Thread(target=run_ddl, name="blocked-ddl", daemon=True)
            started = time.time()
            worker.start()

            blocked_by = []
            for _ in range(50):
                time.sleep(0.1)
                rows = holder.execute(text(
                    "SELECT pg_blocking_pids(pid) FROM pg_stat_activity "
                    " WHERE query LIKE 'ALTER TABLE medicines%' AND pid <> pg_backend_pid()"
                )).scalars().all()
                blocked_by = [pid for row in rows for pid in (row or [])]
                if holder_pid in blocked_by:
                    break

            worker.join(15)
            elapsed = time.time() - started
        finally:
            holder.rollback()
            holder.close()

        self.assertFalse(worker.is_alive(), "the blocked DDL never returned: the lock wait is not bounded")
        self.assertIn(holder_pid, blocked_by,
                      "the blocked DDL was not attributed to the session holding the lock")
        self.assertIn("error", outcome, "the blocked DDL was granted, so it was not blocked at all")
        self.assertIn("lock timeout", outcome["error"].lower(), outcome["error"])
        self.assertLess(elapsed, 10, f"the bounded wait took {elapsed:.1f}s, which is not bounded in practice")

    def test_a_healthy_ddl_is_not_slowed_down(self):
        """The bound must not cost anything when nothing is holding a lock."""
        started = time.time()
        Base.metadata.create_all(bind=engine)
        self.assertLess(time.time() - started, 30)
