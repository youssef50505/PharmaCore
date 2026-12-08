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
import warnings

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

    def test_a_terminated_leak_is_reported_with_its_pid_database_and_statement(self):
        """Terminating the leak makes it harmless, which makes it silent: the log has to name it (#1374)."""
        import conftest  # the suite's own conftest, already loaded by pytest

        leak = engine.connect()
        try:
            leak.execute(text("BEGIN"))
            # the pid first, then the statement the session is left sitting on, so the warning has to report the
            # latter: pg_stat_activity.query is the most recent statement, not the one that took the lock
            leak_pid = leak.execute(text("SELECT pg_backend_pid()")).scalar()
            leak.execute(text("SELECT count(*) FROM medicines"))  # AccessShareLock, abandoned on purpose
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                terminated = conftest.terminate_stale_backends()
        finally:
            try:
                leak.close()
            except Exception:  # it was terminated, so closing it is allowed to be noisy
                pass

        self.assertGreaterEqual(terminated, 1, "the leaked session was not terminated at all")
        lines = [str(warning.message) for warning in caught]
        self.assertTrue(any(f"pid {leak_pid}" in line for line in lines),
                        f"nothing named the pid {leak_pid} that was terminated: {lines}")
        with engine.connect() as conn:
            database = conn.execute(text("SELECT current_database()")).scalar()
        self.assertTrue(any(str(database) in line for line in lines),
                        f"nothing named the database {database} the leak was on: {lines}")
        self.assertTrue(any("medicines" in line for line in lines),
                        f"nothing named the statement the leaked session was sitting on: {lines}")

    def test_a_leaked_idle_transaction_cannot_block_the_schema_reset(self):
        """The leak that caused the stall is cleared before the drop, not waited out after it (#1374).

        A session left idle in transaction holds AccessShareLock on medicines. Before the fix that is enough
        to make the next module's drop_all wait forever; now it is terminated first, so the reset proceeds.
        """
        leak = engine.connect()
        try:
            leak.execute(text("BEGIN"))
            leak.execute(text("SELECT count(*) FROM medicines"))  # AccessShareLock, abandoned on purpose
            started = time.time()
            Base.metadata.drop_all(bind=engine)
            Base.metadata.create_all(bind=engine)
            elapsed = time.time() - started
        finally:
            try:
                leak.close()
            except Exception:  # it was terminated, so closing it is allowed to be noisy
                pass
        self.assertLess(elapsed, 30, f"the schema reset took {elapsed:.1f}s with a leaked idle session open")


class StaleBackendGuard(unittest.TestCase):
    """The cleanup may only ever touch this suite's own databases, and only sessions that are idle."""

    def test_only_a_suite_database_may_be_cleaned(self):
        import conftest  # the suite's own conftest, already loaded by pytest

        self.assertTrue(conftest.may_terminate_stale_backends("pharmacore_suite_5"))
        self.assertTrue(conftest.may_terminate_stale_backends("pharmacore_suite_ci_12"))
        # The tests-alone sweep creates pharmacore_alone_<shard>, one scratch database per shard. They are ours
        # too, and the #1374 protection has to reach them: without it a leak there hangs the shard, which is what
        # happened to shard 5 on 2026-12-08.
        self.assertTrue(conftest.may_terminate_stale_backends("pharmacore_alone_5"))
        self.assertTrue(conftest.may_terminate_stale_backends("pharmacore_alone_ci_8"))
        for name in ("pharmacore", "postgres", "template1", "", None, "pharmacore_suite", "pharmacore_alone",
                     "pharmacore_suite_5; DROP TABLE medicines", "pharmacore_suite_5 ",
                     "pharmacore_alone_5 "):
            self.assertFalse(conftest.may_terminate_stale_backends(name), f"{name!r} must never be cleaned up")
