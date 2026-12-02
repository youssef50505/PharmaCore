"""schema_is_behind (reported as schema_needs_upgrade after a restore) must match the start-up guard:
an older Alembic revision with no missing column still counts as behind."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_schemabehind_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine, text  # noqa: E402

import app.core.schema_guard as sg  # noqa: E402
from app.core.database import Base  # noqa: E402


class SchemaIsBehindTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{(TMP / 'x.db').as_posix()}")
        Base.metadata.drop_all(self.engine)
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(64) NOT NULL)"))
            conn.execute(text("DELETE FROM alembic_version"))

    def tearDown(self):
        self.engine.dispose()

    def _stamp(self, rev):
        with self.engine.begin() as conn:
            conn.execute(text("INSERT INTO alembic_version VALUES (:r)"), {"r": rev})

    def test_current_revision_is_not_behind(self):
        self._stamp(sg._revisions(self.engine)[1])
        self.assertFalse(sg.schema_is_behind(self.engine))

    def test_older_revision_without_missing_columns_is_behind(self):
        self._stamp("0030_sqlite_value_triggers")
        self.assertEqual(sg.missing_columns(self.engine), [])
        self.assertTrue(sg.schema_is_behind(self.engine))

    def test_untracked_database_with_all_columns_is_not_behind(self):
        self.assertFalse(sg.schema_is_behind(self.engine))


if __name__ == "__main__":
    unittest.main()
