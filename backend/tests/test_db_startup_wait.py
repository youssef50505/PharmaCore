"""Boot-time wait for a database that is not up yet (app/core/db_startup.py). No real server needed."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(tempfile.mkdtemp(prefix='pharmacore_dbwait_')) / 'w.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy.exc import OperationalError  # noqa: E402

from app.core.db_startup import wait_for_database  # noqa: E402


def _err(msg):
    return OperationalError("SELECT 1", {}, Exception(msg))


class FakeEngine:
    """connect() raises the queued errors, then answers."""

    def __init__(self, errors, dialect="postgresql"):
        self.errors = list(errors)
        self.dialect = mock.Mock()
        self.dialect.name = dialect
        self.calls = 0

    def connect(self):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        conn = mock.MagicMock()
        conn.__enter__.return_value = conn
        return conn


class Clock:
    def __init__(self):
        self.t = 0.0

    def sleep(self, s):
        self.t += s

    def now(self):
        return self.t


class WaitForDatabaseTests(unittest.TestCase):
    def run_wait(self, eng, timeout=60):
        c = Clock()
        return wait_for_database(eng, timeout_seconds=timeout, interval=2.0, sleep=c.sleep, monotonic=c.now), c

    def test_sqlite_never_waits(self):
        eng = FakeEngine([_err("connection refused")], dialect="sqlite")
        self.assertEqual(self.run_wait(eng)[0], 0.0)
        self.assertEqual(eng.calls, 0)

    def test_database_up_at_once_costs_nothing(self):
        eng = FakeEngine([])
        self.assertEqual(self.run_wait(eng)[0], 0.0)
        self.assertEqual(eng.calls, 1)

    def test_refused_then_up_waits_and_returns(self):
        eng = FakeEngine([_err('connection to server at "127.0.0.1", port 5432 failed: Connection refused')] * 3)
        waited, _ = self.run_wait(eng)
        self.assertEqual(eng.calls, 4)
        self.assertEqual(waited, 6.0)

    def test_still_down_after_the_limit_raises_the_real_error(self):
        eng = FakeEngine([_err("connection refused")] * 100)
        with self.assertRaises(OperationalError):
            self.run_wait(eng, timeout=10)
        self.assertLessEqual(eng.calls, 6)

    def test_zero_timeout_means_no_waiting(self):
        eng = FakeEngine([_err("connection refused")] * 5)
        with self.assertRaises(OperationalError):
            self.run_wait(eng, timeout=0)
        self.assertEqual(eng.calls, 1)

    def test_wrong_password_fails_at_once(self):
        eng = FakeEngine([_err('connection to server failed: FATAL:  password authentication failed for user "postgres"')] * 5)
        with self.assertRaises(OperationalError):
            self.run_wait(eng)
        self.assertEqual(eng.calls, 1)

    def test_missing_database_fails_at_once(self):
        eng = FakeEngine([_err('connection to server failed: FATAL:  database "pharmacore" does not exist')] * 5)
        with self.assertRaises(OperationalError):
            self.run_wait(eng)
        self.assertEqual(eng.calls, 1)

    def test_non_outage_error_fails_at_once(self):
        eng = FakeEngine([ValueError("bad url")] * 5)
        with self.assertRaises(ValueError):
            self.run_wait(eng)
        self.assertEqual(eng.calls, 1)


if __name__ == "__main__":
    unittest.main()
