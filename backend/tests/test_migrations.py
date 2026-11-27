"""Alembic: upgrading an empty database builds the same tables as the application, and head is the latest revision."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alembic_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mig.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.database import Base, engine  # noqa: E402
from app import models  # noqa: E402,F401


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class MigrationTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_single_head_is_the_latest_revision(self):
        heads = ScriptDirectory.from_config(cfg()).get_heads()
        self.assertEqual(heads, ["0004_one_open_shift_rota_guard"])

    def test_upgrade_creates_all_application_tables(self):
        # Migrate a private, empty database. The app engine is shared with other test modules when
        # the whole suite runs in one process and already holds data, which is not what this checks.
        own = create_engine(f"sqlite:///{(TMP / 'private_mig.db').as_posix()}")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            have = set(inspect(own).get_table_names())
            want = set(Base.metadata.tables.keys())
            self.assertTrue(want <= have, f"missing tables: {sorted(want - have)}")
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), "0004_one_open_shift_rota_guard")
            self._check_weekly_off(own)
        finally:
            own.dispose()

    def _check_weekly_off(self, engine):
        # 0002 widened users.weekly_off: the whole seven-day comma list must fit
        weekly_off_len = inspect(engine).get_columns("users")
        weekly_off_len = [c for c in weekly_off_len if c["name"] == "weekly_off"][0]["type"].length
        self.assertGreaterEqual(weekly_off_len, 120)


if __name__ == "__main__":
    unittest.main()
