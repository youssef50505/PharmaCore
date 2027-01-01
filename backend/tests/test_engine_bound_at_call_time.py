"""#2499 - read the engine when the code runs, not when the module is imported.

A module that does `from app.core.database import SessionLocal, engine` keeps whatever engine was bound at import
time. Anything that rebinds the engine later (a test, a restored database, a reconnect) leaves that module talking to
the old one, and the failure shows up as data written to the wrong place rather than as an error.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_engine_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'engine.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app.core.database as dbm  # noqa: E402
from app.modules.platform import backup_service, backups, restore_service  # noqa: E402

MODULES = (backups, backup_service, restore_service)


class EngineIsReadAtCallTimeTests(unittest.TestCase):
    def test_no_backup_module_imports_the_engine_or_session_by_name(self):
        for mod in MODULES:
            src = Path(mod.__file__).read_text(encoding="utf-8")
            self.assertNotIn("from app.core.database import SessionLocal", src, mod.__name__)
            for line in src.splitlines():
                if line.startswith("from app.core.database import"):
                    names = [n.strip() for n in line.split("import", 1)[1].split(",")]
                    self.assertNotIn("engine", names, f"{mod.__name__}: {line}")

    def test_the_live_path_follows_a_rebound_engine(self):
        fake = mock.Mock()
        fake.url.database = "/tmp/somewhere_else.db"
        with mock.patch.object(dbm, "engine", fake):
            self.assertEqual(backups.live_sqlite_path(), Path("/tmp/somewhere_else.db"))

    def test_the_background_session_follows_a_rebound_sessionlocal(self):
        sentinel = object()
        with mock.patch.object(dbm, "SessionLocal", lambda: sentinel):
            self.assertIs(backups._new_session(), sentinel)


if __name__ == "__main__":
    unittest.main()
