"""Graceful shutdown: the lifespan cleanup must actually stop the background loops and say so.

app/main.py starts a backup-scheduler loop and a session-sweeper loop at startup and cancels
them in the lifespan finally block, then disposes the engine. If a refactor drops the cancel
or the await, a `docker stop` / Ctrl+C / service stop would abandon a backup tick mid-write
and leave pooled connections open. This pins the behavior."""
import asyncio
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_gsd_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gsd.db').as_posix()}"
os.environ["PHARMACORE_SESSION_SWEEP_SECONDS"] = "1"  # the sweeper task must exist, not be disabled
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.main import app  # noqa: E402


class GracefulShutdownTests(unittest.TestCase):
    def test_background_loops_stop_and_shutdown_is_logged(self):
        async def run():
            with self.assertLogs("pharmacore", level="INFO") as cm:
                async with app.router.lifespan_context(app):
                    # startup is done once we are inside: both loops must be running
                    background = [
                        t for t in asyncio.all_tasks()
                        if t is not asyncio.current_task() and not t.done()
                        and getattr(t.get_coro(), "__name__", "") in ("_backup_scheduler", "_session_sweeper", "_eta_worker")
                    ]
                    names = {t.get_coro().__name__ for t in background}
                    self.assertEqual(names, {"_backup_scheduler", "_session_sweeper", "_eta_worker"},
                                     "all background loops must start with the app")
                # after the lifespan exits every loop task must be finished, not left running
                still_running = [t.get_coro().__name__ for t in background if not t.done()]
                self.assertEqual(still_running, [], f"background loops survived shutdown: {still_running}")
                self.assertTrue(all(t.cancelled() or t.done() for t in background))
            return cm.output

        output = asyncio.run(run())
        self.assertTrue(any("PharmaCore stopped cleanly" in line for line in output),
                        f"the clean-shutdown log line is missing: {output}")


if __name__ == "__main__":
    unittest.main()
