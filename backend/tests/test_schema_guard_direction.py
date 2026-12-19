"""The start-up guard says which way the database is off, and names a remedy that can actually help.

One branch used to cover both directions, so an older build meeting a database migrated by a newer one printed
"the schema is older than this version ... run safe_upgrade", and safe_upgrade answers STOP on that database and
changes nothing. The operator was sent to the one command that could not help. The desktop shell already tells
the two apart by revision number; this is the Docker and LAN-server operator, who reads the log line.

The guard now separates them: a stored revision this build does not ship is a newer database (or a revision set
by hand), and the message says so, says nothing was changed, and says not to run safe_upgrade. A stored revision
this build does ship but that is not head is the older case, unchanged.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_schema_guard_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'guard.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app.core.schema_guard import SchemaOutOfDate, assert_schema_current, schema_is_behind  # noqa: E402


def _script():
    cfg = Config()
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    return ScriptDirectory.from_config(cfg)


def set_revision(revision):
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"))
        conn.execute(text("DELETE FROM alembic_version"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES (:r)"), {"r": revision})


class SchemaGuardDirectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.script = _script()
        cls.head = cls.script.get_current_head()
        # the oldest revision this build ships: known, but not head
        cls.old = list(cls.script.walk_revisions())[-1].revision

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_database_from_a_newer_build_is_told_it_is_newer(self):
        set_revision("0099_future_from_a_newer_build")
        with self.assertRaises(SchemaOutOfDate) as ctx:
            assert_schema_current()
        message = str(ctx.exception)
        self.assertIn("Can't locate revision 0099_future_from_a_newer_build", message)
        self.assertIn("newer than this version of PharmaCore", message)
        self.assertIn("Install the newer version again", message)
        self.assertIn("Do not run `python -m app.safe_upgrade`", message)
        self.assertNotIn("is older than this version", message, "the whole defect was this sentence on a newer database")

    def test_a_database_behind_this_build_is_still_told_it_is_older(self):
        set_revision(self.old)
        with self.assertRaises(SchemaOutOfDate) as ctx:
            assert_schema_current()
        message = str(ctx.exception)
        self.assertIn("older than this version of PharmaCore", message)
        self.assertIn("safe_upgrade", message)
        self.assertNotIn("newer than this version", message)

    def test_an_up_to_date_database_passes(self):
        set_revision(self.head)
        assert_schema_current()  # must not raise
        self.assertFalse(schema_is_behind(engine))

    def test_schema_is_behind_is_still_true_in_both_directions(self):
        set_revision("0099_future_from_a_newer_build")
        self.assertTrue(schema_is_behind(engine), "a newer database is still not the schema this build expects")
        set_revision(self.old)
        self.assertTrue(schema_is_behind(engine))


if __name__ == "__main__":
    unittest.main()
