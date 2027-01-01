"""Engine settings for PostgreSQL and a clean shutdown."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_res_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'res.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import database  # noqa: E402
from app.main import app  # noqa: E402


class EngineOptionsTests(unittest.TestCase):
    def test_postgres_gets_bounded_connects_and_recycling(self):
        o = database.engine_options(False)
        self.assertTrue(o["pool_pre_ping"])
        self.assertGreater(o["pool_recycle"], 0)
        self.assertGreater(o["pool_timeout"], 0)
        self.assertGreater(o["connect_args"]["connect_timeout"], 0)
        self.assertGreater(o["pool_size"], 0)

    def test_postgres_options_are_tunable(self):
        os.environ["PHARMACORE_DB_POOL_RECYCLE"] = "123"
        try:
            self.assertEqual(database.engine_options(False)["pool_recycle"], 123)
        finally:
            del os.environ["PHARMACORE_DB_POOL_RECYCLE"]

    def test_request_threads_never_outnumber_what_the_pool_can_serve_nested(self):
        o = database.engine_options(False)
        total = o["pool_size"] + o["max_overflow"]
        budget = database.worker_thread_budget(o["pool_size"], o["max_overflow"])
        self.assertGreaterEqual(total, 3 * budget - 2)  # up to three connections per thread, pool never starved
        self.assertLessEqual(total, 90)  # stays under PostgreSQL's default max_connections of 100
        self.assertEqual(database.worker_thread_budget(10, 20), 10)
        self.assertEqual(database.worker_thread_budget(1, 0), 4)  # never starves the server of threads

    def test_sqlite_options_unchanged(self):
        o = database.engine_options(True)
        self.assertEqual(o["connect_args"], {"check_same_thread": False, "timeout": 30})
        self.assertNotIn("pool_size", o)


class ShutdownTests(unittest.TestCase):
    def test_shutdown_waits_for_background_tasks_and_disposes_the_engine(self):
        import asyncio
        from app import main
        disposed = []
        real_dispose = database.engine.dispose
        finished = []

        async def slow_loop():
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                await asyncio.sleep(0.05)  # cleanup that must be allowed to finish
                finished.append(True)
                raise

        orig_sched = main._backup_scheduler
        main._backup_scheduler = slow_loop
        database.engine.dispose = lambda *a, **k: (disposed.append(bool(finished)), real_dispose(*a, **k))[1]
        try:
            with TestClient(app):
                pass
        finally:
            main._backup_scheduler = orig_sched
            database.engine.dispose = real_dispose
        self.assertEqual(finished, [True], "the background task must finish its cleanup before shutdown completes")
        self.assertEqual(disposed, [True], "the engine is disposed after the tasks have stopped")


if __name__ == "__main__":
    unittest.main()
