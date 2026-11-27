"""Alembic baseline: upgrading an empty database builds the same tables as the application, and head is the baseline."""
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
from sqlalchemy import inspect, text  # noqa: E402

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

    def test_single_head_is_the_baseline(self):
        heads = ScriptDirectory.from_config(cfg()).get_heads()
        self.assertEqual(heads, ["0001_baseline"])

    def test_upgrade_creates_all_application_tables(self):
        command.upgrade(cfg(), "head")
        have = set(inspect(engine).get_table_names())
        want = set(Base.metadata.tables.keys())
        self.assertTrue(want <= have, f"missing tables: {sorted(want - have)}")
        with engine.connect() as c:
            self.assertEqual(c.execute(text("SELECT version_num FROM alembic_version")).scalar(), "0001_baseline")


if __name__ == "__main__":
    unittest.main()
