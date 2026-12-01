"""A database outage answers 503 + Retry-After (not a bare 500); real bugs and lock conflicts stay what they are."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(tempfile.mkdtemp(prefix='pc_dbav_')) / 'a.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import psycopg2  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeoutError, IntegrityError  # noqa: E402

from app.core.db_availability import RETRY_AFTER_SECONDS, is_database_unavailable  # noqa: E402


def _op_error(msg, pgcode=None):
    orig = psycopg2.OperationalError(msg)
    if pgcode:
        # pgcode is read-only on psycopg2 errors: use a stand-in that carries it
        orig = type("E", (psycopg2.OperationalError,), {"pgcode": pgcode})(msg)
    return OperationalError("SELECT 1", {}, orig)


class ClassifierTests(unittest.TestCase):
    def test_refused_connection_is_an_outage(self):
        self.assertTrue(is_database_unavailable(_op_error('connection to server at "10.0.0.5", port 5432 failed: Connection refused')))

    def test_server_shutdown_and_crash_codes(self):
        for code in ("57P01", "57P02", "57P03", "08006", "53300"):
            self.assertTrue(is_database_unavailable(_op_error("x", code)), code)

    def test_pool_exhaustion_is_an_outage(self):
        self.assertTrue(is_database_unavailable(PoolTimeoutError("QueuePool limit of size 10 overflow 20 reached")))

    def test_invalidated_connection_is_an_outage(self):
        err = _op_error("server closed the connection unexpectedly")
        err.connection_invalidated = True
        self.assertTrue(is_database_unavailable(err))

    def test_deadlock_and_serialization_failures_are_not(self):
        self.assertFalse(is_database_unavailable(_op_error("deadlock detected", "40P01")))
        self.assertFalse(is_database_unavailable(_op_error("could not serialize access", "40001")))

    def test_session_reused_after_a_restart_invalidated_its_connection_is_an_outage(self):
        from sqlalchemy.exc import PendingRollbackError
        e = PendingRollbackError("Can't reconnect until invalid transaction is rolled back.  Please rollback() fully before proceeding")
        self.assertTrue(is_database_unavailable(e))

    def test_pending_rollback_after_a_failed_flush_is_still_a_bug(self):
        from sqlalchemy.exc import PendingRollbackError
        e = PendingRollbackError("This Session's transaction has been rolled back due to a previous exception during flush.")
        self.assertFalse(is_database_unavailable(e))

    def test_programming_errors_are_not(self):
        self.assertFalse(is_database_unavailable(ValueError("boom")))
        self.assertFalse(is_database_unavailable(IntegrityError("INSERT", {}, psycopg2.IntegrityError("duplicate key"))))

    def test_wrapped_cause_is_found(self):
        try:
            try:
                raise _op_error("could not connect to server")
            except OperationalError as inner:
                raise RuntimeError("wrapper") from inner
        except RuntimeError as outer:
            self.assertTrue(is_database_unavailable(outer))


class HandlerTests(unittest.TestCase):
    def test_api_answers_503_with_retry_after(self):
        from app.main import app
        from app.core import database

        def boom(*a, **k):
            raise _op_error('connection to server at "192.168.1.100", port 5432 failed: timeout expired')

        client = TestClient(app, raise_server_exceptions=False)
        with mock.patch.object(database.engine, "connect", side_effect=boom):
            r = client.post("/api/auth/login", json={"username": "x", "password": "y"})
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.headers.get("retry-after"), str(RETRY_AFTER_SECONDS))
        self.assertEqual(r.json()["code"], "database_unavailable")


if __name__ == "__main__":
    unittest.main()
