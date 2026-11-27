"""Alembic env.py and the 0007 downgrade: review fixes (docs/review/migrations.md)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_migreview_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402

from app.core.database import engine  # noqa: E402


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class EnvReviewTests(unittest.TestCase):
    def test_foreign_keys_are_on_again_after_a_migration_run_on_the_app_engine(self):
        command.upgrade(cfg(), "head")
        if engine.dialect.name != "sqlite":
            self.skipTest("foreign_keys is a SQLite pragma; PostgreSQL always enforces them")
        with engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("PRAGMA foreign_keys").scalar(), 1)

    def test_0007_downgrade_works_when_the_index_is_missing(self):
        """The app's start-up ALTER can add branch_id without the index; the downgrade must not need it."""
        command.upgrade(cfg(), "head")
        with engine.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS ix_supplier_payments_branch_id"))
        command.downgrade(cfg(), "0006_register_missing_fks")
        cols = {c["name"] for c in inspect(engine).get_columns("supplier_payments")}
        self.assertNotIn("branch_id", cols)


if __name__ == "__main__":
    unittest.main()
