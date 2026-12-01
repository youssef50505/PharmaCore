"""Migration 0053: unique supplier name-pair index refuses with a listing on duplicates, changes no data,
and round-trips. The index compares trimmed, case-insensitive (name_en, name_ar), same as the service."""
import os
import sys
import tempfile
import unittest

from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mig0053_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mig.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402


def _index_names(own):
    # SQLAlchemy's SQLite reflection skips expression-based indexes; read sqlite_master instead
    with own.connect() as conn:
        return {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='suppliers'"))}


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


INSERT = ("INSERT INTO suppliers (name_en, name_ar, phone, is_active) "
          "VALUES (:en, :ar, '', 1)")


class SupplierNameUniqueMigrationTests(unittest.TestCase):
    def _db(self, name):
        return create_engine(f"sqlite:///{(TMP / name).as_posix()}")

    def _to_0052(self, own, c):
        with own.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "0052_credit_paid_return_split")

    def test_clean_upgrade_creates_the_functional_index(self):
        own = self._db("clean0053.db")
        try:
            c = cfg()
            self._to_0052(own, c)
            with own.begin() as conn:
                conn.execute(text(INSERT), {"en": "Al-Nil", "ar": "النيل"})
                conn.execute(text(INSERT), {"en": "Al-Nil", "ar": "غير النيل"})
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            self.assertIn("uq_suppliers_name_pair", _index_names(own))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM suppliers")).scalar(), 2)
                # the index enforces the trimmed, case-insensitive pair: a twin insert fails
                with self.assertRaises(Exception):
                    conn.execute(text(INSERT), {"en": "  al-nil ", "ar": "النيل"})
                    conn.execute(text("SELECT 1"))
        finally:
            own.dispose()

    def test_aborts_on_existing_duplicates_and_changes_nothing(self):
        own = self._db("dup0053.db")
        try:
            c = cfg()
            self._to_0052(own, c)
            with own.begin() as conn:
                conn.execute(text(INSERT), {"en": "Twin", "ar": "توأم"})
                conn.execute(text(INSERT), {"en": " twin ", "ar": "توأم"})
                conn.execute(text(INSERT), {"en": "Other", "ar": "آخر"})
            with self.assertRaises(Exception) as cm:
                with own.begin() as conn:
                    c.attributes["connection"] = conn
                    command.upgrade(c, "head")
            self.assertIn("unique supplier-name index", str(cm.exception))
            self.assertIn("twin", str(cm.exception))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT COUNT(*) FROM suppliers")).scalar(), 3)
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(),
                                 "0052_credit_paid_return_split")
            self.assertNotIn("uq_suppliers_name_pair", _index_names(own))
        finally:
            own.dispose()

    def test_upgrade_then_downgrade_drops_only_the_index(self):
        own = self._db("roundtrip0053.db")
        try:
            c = cfg()
            self._to_0052(own, c)
            with own.begin() as conn:
                conn.execute(text(INSERT), {"en": "Stay", "ar": "يبقى"})
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
                command.downgrade(c, "0052_credit_paid_return_split")
            self.assertNotIn("uq_suppliers_name_pair", _index_names(own))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT name_en FROM suppliers")).scalar(), "Stay")
        finally:
            own.dispose()


if __name__ == "__main__":
    unittest.main()
