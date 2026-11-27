"""bootstrap_lock: N uvicorn workers booting at once take turns on PostgreSQL (LAN multi-POS server).

The real-database test runs when PHARMACORE_TEST_PG points at a scratch PostgreSQL (same convention as the
other PostgreSQL tests); the rest runs everywhere.
"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(tempfile.mkdtemp(prefix='pc_bl_')) / 'bl.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine  # noqa: E402

from app.core.concurrency import bootstrap_lock  # noqa: E402


class BootstrapLockSqliteTests(unittest.TestCase):
    def test_sqlite_is_a_plain_noop(self):
        eng = create_engine("sqlite://")
        ran = []
        with bootstrap_lock(eng):
            ran.append(1)
        self.assertEqual(ran, [1])

    def test_body_exception_propagates_and_lock_is_released(self):
        eng = mock.MagicMock()
        eng.dialect.name = "postgresql"
        conn = eng.connect.return_value
        conn.exec_driver_sql.return_value.scalar.return_value = True
        with self.assertRaises(ValueError):
            with bootstrap_lock(eng):
                raise ValueError("boom")
        sqls = [c.args[0] for c in conn.exec_driver_sql.call_args_list]
        self.assertTrue(any("pg_advisory_unlock" in s for s in sqls))
        conn.close.assert_called_once()

    def test_gives_up_with_a_clear_message_when_the_lock_never_frees(self):
        eng = mock.MagicMock()
        eng.dialect.name = "postgresql"
        conn = eng.connect.return_value
        conn.exec_driver_sql.return_value.scalar.return_value = False
        with self.assertRaisesRegex(RuntimeError, "startup lock"):
            with bootstrap_lock(eng, timeout_seconds=0.3):
                pass
        conn.close.assert_called_once()


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class BootstrapLockPostgresTests(unittest.TestCase):
    def test_workers_never_overlap(self):
        eng = create_engine(os.environ["PHARMACORE_TEST_PG"], pool_size=10)
        guard = threading.Lock()
        state = {"inside": 0, "max": 0, "done": 0}

        def worker():
            with bootstrap_lock(eng, key=0x70C0DE):
                with guard:
                    state["inside"] += 1
                    state["max"] = max(state["max"], state["inside"])
                time.sleep(0.15)
                with guard:
                    state["inside"] -= 1
                    state["done"] += 1

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        eng.dispose()
        self.assertEqual(state["done"], 6)
        self.assertEqual(state["max"], 1, "two workers were inside the boot section at once")

    def test_a_dead_worker_releases_the_lock(self):
        eng = create_engine(os.environ["PHARMACORE_TEST_PG"], pool_size=5)
        holder = eng.connect()
        holder.exec_driver_sql("SELECT pg_advisory_lock(%s)", (0x70C0DF,))
        holder.commit()
        got = []

        def waiter():
            with bootstrap_lock(eng, key=0x70C0DF, timeout_seconds=10):
                got.append(True)

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.5)
        self.assertEqual(got, [])
        holder.invalidate()  # the holder "crashes": its connection is gone
        t.join(15)
        eng.dispose()
        self.assertEqual(got, [True])


if __name__ == "__main__":
    unittest.main()
