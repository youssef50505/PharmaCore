"""The DDL bound, measured on its own database, in its own job.

`tests/conftest.py` gives every module's `drop_all`/`create_all` a server-side `statement_timeout`, because a shard
sat 83 minutes inside a DROP TABLE waiting for a session that was idle in transaction (#2678). The bound lives on a
connection conftest owns, which is exactly the kind of code that has to be measured rather than believed: three
defects in it were caught by CI and none by reading it.

This file runs in the `ddl-bound` job against its own database (`pharmacore_ddl_bound`), never inside a shard. A test
that can drop a schema must not share one with 1500 other tests: the first version of the measurement dropped the
whole schema and took every module after it down with "relation branches does not exist".

What is proved here:
  * a DDL behind a lock this suite may not clean up ends in seconds, saying the bound fired, not in 83 minutes;
  * the connection that carried the bound goes home without it (a pooled connection still holding a 5s timeout hands
    the next test an unexplained failure);
  * the reset on that connection is committed, not rolled back (an Engine bind committed it, and rolling it back
    drops the schema the module just built);
  * the caller's bind is replaced whether it was passed positionally or by name.
"""
import os
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import Column, Integer, MetaData, Table, inspect, text  # noqa: E402

from app.core.database import engine  # noqa: E402


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "this file needs the ddl-bound job's PostgreSQL")
class TheBoundIsReal(unittest.TestCase):
    def setUp(self):
        import conftest

        self.conftest = conftest
        self._old_terminate = conftest._TERMINATE_STALE
        self._old_timeout = conftest.DDL_TIMEOUT

    def tearDown(self):
        self.conftest._TERMINATE_STALE = self._old_terminate
        self.conftest.DDL_TIMEOUT = self._old_timeout

    def test_a_ddl_behind_a_lock_we_may_not_clean_up_ends_in_seconds(self):
        """The shape the shard hung in: a lock held from an idle-in-transaction session, and no cleanup allowed."""
        probe = MetaData()
        Table("bounded_ddl_probe", probe, Column("id", Integer, primary_key=True))
        probe.create_all(bind=engine)
        leak = engine.connect()
        self.conftest._TERMINATE_STALE = False  # the cleanup cannot help here
        self.conftest.DDL_TIMEOUT = "5s"        # so the server-side bound is the only thing left
        raised = None
        started = time.time()
        try:
            leak.execute(text("BEGIN"))
            leak.execute(text("SELECT count(*) FROM bounded_ddl_probe"))  # AccessShareLock, held on purpose
            try:
                probe.drop_all(bind=engine)
            except Exception as exc:  # the bounded DDL's own AssertionError, or the driver's error
                raised = exc
            elapsed = time.time() - started
        finally:
            self.conftest._TERMINATE_STALE = self._old_terminate
            self.conftest.DDL_TIMEOUT = self._old_timeout
            try:
                leak.rollback()
                leak.close()
            except Exception:  # it may have been terminated; closing is allowed to be noisy
                pass
            probe.drop_all(bind=engine)

        self.assertIsNotNone(raised, "the DDL behind an idle-in-transaction session did not fail at all")
        self.assertIn("timeout", str(raised).lower(), f"the failure does not say the bound fired: {raised}")
        self.assertLess(elapsed, 60, f"the DDL took {elapsed:.1f}s behind a held lock, which is not a bound")
        self.assertFalse(inspect(engine).has_table("bounded_ddl_probe"),
                         "the probe table was left behind, so the cleanup did not run")

    def test_the_bounded_connection_is_cleared_before_it_goes_home(self):
        """A pooled connection returned still carrying the bound hands the next test an unexplained timeout.

        Asked on the connection itself, not through the pool: the pool is free to hand out a different one, and the
        first version of this check failed on exactly that instead of on the thing it was testing.
        """
        conn = self.conftest._ddl_connection()
        self.assertIsNotNone(conn, "no bounded connection was handed out at all")
        try:
            self.assertNotEqual(conn.exec_driver_sql("SHOW statement_timeout").scalar(), "0",
                                "the bound was never set in the first place")
            self.conftest._settle_ddl_connection(conn, commit=True)
            self.assertEqual(conn.exec_driver_sql("SHOW statement_timeout").scalar(), "0",
                             "the connection kept the bound after a successful reset")
            conn.exec_driver_sql("SET statement_timeout = '7s'")
            self.conftest._settle_ddl_connection(conn, commit=False)
            self.assertEqual(conn.exec_driver_sql("SHOW statement_timeout").scalar(), "0",
                             "the connection kept the bound after a failed reset")
        finally:
            conn.close()


class TheBoundConnectionIsCommitted(unittest.TestCase):
    """The DDL runs on a connection conftest owns, so conftest has to commit it.

    This runs without PostgreSQL on purpose: the transaction handling is SQLAlchemy's, and the version that rolled
    the reset back dropped the schema in every module that ran after it.
    """

    def test_a_reset_that_runs_is_committed(self):
        import conftest

        probe = MetaData()
        Table("bounded_ddl_commit_probe", probe, Column("id", Integer, primary_key=True))
        conn = engine.connect()
        original = conftest._ddl_connection
        conftest._ddl_connection = lambda: conn
        try:
            conftest._run_bounded_ddl(probe.create_all, (), {"bind": engine}, "probe")
        finally:
            conftest._ddl_connection = original
        try:
            self.assertTrue(inspect(engine).has_table("bounded_ddl_commit_probe"),
                            "the DDL was rolled back instead of committed, so the schema would vanish")
        finally:
            probe.drop_all(bind=engine)


class TheCallerBindIsReplaced(unittest.TestCase):
    """`drop_all(engine)` and `drop_all(bind=engine)` are both common, and adding a `bind` keyword to the first
    raises "got multiple values for argument 'bind'" - which is how the replacement first landed."""

    def test_a_positional_bind_is_replaced(self):
        import conftest

        args, kwargs = conftest._bind_for_bounded_ddl(("engine",), {"checkfirst": True}, "bounded")
        self.assertEqual(args, ("bounded",))
        self.assertEqual(kwargs, {"checkfirst": True})

    def test_a_named_bind_is_replaced(self):
        import conftest

        args, kwargs = conftest._bind_for_bounded_ddl((), {"bind": "engine", "checkfirst": True}, "bounded")
        self.assertEqual(args, ())
        self.assertEqual(kwargs, {"bind": "bounded", "checkfirst": True})

    def test_a_call_with_no_bind_gets_one(self):
        import conftest

        args, kwargs = conftest._bind_for_bounded_ddl((), {}, "bounded")
        self.assertEqual((args, kwargs), ((), {"bind": "bounded"}))


if __name__ == "__main__":
    unittest.main()
