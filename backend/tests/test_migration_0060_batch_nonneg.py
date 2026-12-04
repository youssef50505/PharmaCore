"""Migration 0060: negative stock is refused by the database. Upgrade from an older snapshot (0059) adds the guards,
refuses with a listing when a negative row already exists (changing nothing), and downgrade removes the triggers (D64)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mig0060_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mig.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


def _triggers(own):
    with own.connect() as conn:
        return {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='medicine_batches'"))}


def _as_old_install(conn):
    """Installs created before the guard have no CHECK on medicine_batches: rebuild the table without them."""
    import re
    ddl = conn.execute(text("SELECT sql FROM sqlite_master WHERE type='table' AND name='medicine_batches'")).scalar()
    old = re.sub(r",\s*CONSTRAINT ck_batch_\w+ CHECK \([^)]*\)", "", ddl)
    assert "ck_batch" not in old, old
    conn.execute(text("ALTER TABLE medicine_batches RENAME TO medicine_batches_new"))
    conn.execute(text(old))
    conn.execute(text("DROP TABLE medicine_batches_new"))


def _seed(conn, qty, loose):
    conn.execute(text("INSERT OR IGNORE INTO branches (id, name_en, name_ar, code) VALUES (1, 'B', 'ب', 'B1')"))
    conn.execute(text("INSERT OR IGNORE INTO medicines (id, name_en, name_ar, barcode, purchase_price, selling_price) VALUES (1, 'M', 'م', '111', 1, 2)"))
    conn.execute(text(
        "INSERT INTO medicine_batches (medicine_id, branch_id, batch_number, expiry_date, quantity, initial_quantity, loose_units, purchase_price, selling_price, status) "
        "VALUES (1, 1, :b, '2030-01-01', :q, 10, :l, 1, 2, 'active')"), {"b": f"B{qty}{loose}", "q": qty, "l": loose})


class BatchNonNegativeMigrationTests(unittest.TestCase):
    def _at_0059(self, name):
        own = create_engine(f"sqlite:///{(TMP / name).as_posix()}")
        c = cfg()
        with own.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "0059_party_opening_balances")
        with own.begin() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            _as_old_install(conn)
        return own, c

    def test_upgrade_adds_guards_and_db_refuses_negatives(self):
        own, c = self._at_0059("clean.db")
        with own.begin() as conn:
            _seed(conn, 5, 2)
            c.attributes["connection"] = conn
            command.upgrade(c, "head")
        self.assertTrue({"ck_batch_loose_units_non_negative_ins", "ck_batch_loose_units_non_negative_upd",
                         "ck_batch_quantity_non_negative_ins", "ck_batch_quantity_non_negative_upd"} <= _triggers(own))
        with own.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT quantity, loose_units FROM medicine_batches")).all(), [(5, 2)])
            with self.assertRaises(Exception):
                conn.execute(text("UPDATE medicine_batches SET loose_units = -1"))
        with own.connect() as conn:
            with self.assertRaises(Exception):
                conn.execute(text("UPDATE medicine_batches SET quantity = -1"))
        with own.begin() as conn:
            conn.execute(text("UPDATE medicine_batches SET loose_units = 0, quantity = 0"))  # zero is fine

    def test_existing_negative_row_stops_the_upgrade_and_changes_nothing(self):
        own, c = self._at_0059("dirty.db")
        with own.begin() as conn:
            _seed(conn, 5, -3)
        with self.assertRaises(Exception) as cm:
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
        self.assertIn("0060", str(cm.exception))
        self.assertIn("loose_units >= 0", str(cm.exception))
        self.assertFalse(_triggers(own) & {"ck_batch_loose_units_non_negative_ins"})
        with own.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT loose_units FROM medicine_batches")).scalar(), -3)

    def test_downgrade_removes_the_triggers(self):
        own, c = self._at_0059("down.db")
        with own.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "head")
        with own.begin() as conn:
            c.attributes["connection"] = conn
            command.downgrade(c, "0059_party_opening_balances")
        self.assertFalse({t for t in _triggers(own) if "batch_" in t})

    def test_fresh_model_database_refuses_negative_loose_units(self):
        from app.core.database import Base
        eng = create_engine(f"sqlite:///{(TMP / 'fresh.db').as_posix()}")
        Base.metadata.create_all(bind=eng)
        with eng.begin() as conn:
            _seed(conn, 1, 1)
        with eng.connect() as conn:
            with self.assertRaises(Exception):
                conn.execute(text("UPDATE medicine_batches SET loose_units = -2"))


if __name__ == "__main__":
    unittest.main()
