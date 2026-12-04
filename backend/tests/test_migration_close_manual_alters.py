"""The closing migration replaces main.py's manual start-up ALTERs: old schema in, current schema out, data kept."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_close_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.migration import MigrationContext  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core.database import Base, engine as app_engine  # noqa: E402
from app import models  # noqa: E402,F401
from app.core.schema_guard import SchemaOutOfDate, assert_schema_current, missing_columns  # noqa: E402
from support import run_closing_migration  # noqa: E402

OLD_COLUMNS = {
    "users": ["previous_role", "pin_hash", "token_version", "hire_date", "perm_allow"],
    "medicines": ["tablets_per_strip", "strips_per_box", "egs_tax_code"],
    "sales": ["wallet_fee", "eta_uuid", "driver_name", "idempotency_key"],
    "medicine_batches": ["selling_price", "loose_units"],
}
OLD_INDEXES = ["ix_sales_status", "ix_sales_idempotency_key", "ix_leaves_user_id"]


def _old_database(name: str):
    """A database as the app made it before the columns above existed: built from the models, then stripped."""
    eng = create_engine(f"sqlite:///{(TMP / name).as_posix()}")
    Base.metadata.create_all(bind=eng)
    with eng.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        # an old database has no indexes of the new columns: drop every explicit index first (SQLite refuses otherwise)
        for (ix,) in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")).fetchall():
            conn.execute(text(f"DROP INDEX IF EXISTS {ix}"))
        # an old table has no CHECK on its stock columns (SQLite refuses to drop a column a CHECK names)
        import re
        ddl = conn.execute(text("SELECT sql FROM sqlite_master WHERE type='table' AND name='medicine_batches'")).scalar()
        conn.execute(text("ALTER TABLE medicine_batches RENAME TO medicine_batches_checked"))
        conn.execute(text(re.sub(r",\s*CONSTRAINT ck_batch_\w+ CHECK \([^)]*\)", "", ddl)))
        conn.execute(text("DROP TABLE medicine_batches_checked"))
        for table, cols in OLD_COLUMNS.items():
            for col in cols:
                conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {col}"))
    return eng


class CloseManualAltersTests(unittest.TestCase):
    def test_old_schema_is_brought_to_the_models_and_data_is_kept(self):
        eng = _old_database("old.db")
        try:
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO users (id, username, full_name_en, full_name_ar, password_hash, role, is_active) "
                                  "VALUES (1,'c','C','C','x','cashier',1), (2,'s','S','S','x','shift_manager',1), (3,'a','A','A','x','admin',1)"))
                conn.execute(text("INSERT INTO medicines (id, name_en, name_ar, barcode, purchase_price, selling_price, package_size) VALUES (1,'Panadol','P','b1',1,2,'24 Capsules'), (2,'Syrup','S','b2',1,2,'100 ml')"))
            self.assertTrue(missing_columns(eng))

            run_closing_migration(eng)

            self.assertEqual(missing_columns(eng), [])
            insp = inspect(eng)
            for ix in OLD_INDEXES:
                self.assertIn(ix, {i["name"] for t in ("sales", "leaves") for i in insp.get_indexes(t)})
            with eng.connect() as conn:
                roles = dict(conn.execute(text("SELECT id, role FROM users")).fetchall())
                prev = dict(conn.execute(text("SELECT id, previous_role FROM users")).fetchall())
                tablets = dict(conn.execute(text("SELECT id, tablets_per_strip FROM medicines")).fetchall())
                tokens = [r[0] for r in conn.execute(text("SELECT token_version FROM users"))]
                diffs = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
            self.assertEqual(roles, {1: "assistant", 2: "pharmacist", 3: "admin"})
            self.assertEqual(prev, {1: "cashier", 2: "shift_manager", 3: None})
            self.assertEqual(tablets, {1: 24, 2: 1})  # first-time backfill reads "24 Capsules"
            self.assertEqual(tokens, [0, 0, 0])  # NOT NULL column added with its default
            column_diffs = [d for d in diffs if isinstance(d, tuple) and d[0] in ("add_column", "remove_column", "modify_type")]
            self.assertEqual(column_diffs, [])
        finally:
            eng.dispose()

    def test_is_idempotent_and_does_not_redo_the_unit_backfill(self):
        eng = _old_database("twice.db")
        try:
            with eng.begin() as conn:
                conn.execute(text("INSERT INTO medicines (id, name_en, name_ar, barcode, purchase_price, selling_price, package_size) VALUES (1,'Panadol','P','b1',1,2,'24 Capsules')"))
            run_closing_migration(eng)
            with eng.begin() as conn:  # a pharmacist later sets the real strip size
                conn.execute(text("UPDATE medicines SET strips_per_box = 2, tablets_per_strip = 12 WHERE id = 1"))
            run_closing_migration(eng)
            with eng.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT strips_per_box, tablets_per_strip FROM medicines")).one(), (2, 12))
        finally:
            eng.dispose()

    def test_current_database_is_left_alone(self):
        eng = create_engine(f"sqlite:///{(TMP / 'current.db').as_posix()}")
        try:
            Base.metadata.create_all(bind=eng)
            before = {t: [c["name"] for c in inspect(eng).get_columns(t)] for t in inspect(eng).get_table_names()}
            run_closing_migration(eng)
            after = {t: [c["name"] for c in inspect(eng).get_columns(t)] for t in inspect(eng).get_table_names()}
            self.assertEqual(before, after)
        finally:
            eng.dispose()

    def test_duplicate_bonus_rows_abort_loudly_and_change_nothing(self):
        eng = _old_database("dupbonus.db")
        try:
            with eng.begin() as conn:
                conn.execute(text("DROP INDEX IF EXISTS uq_payroll_bonus_user_month"))
                conn.execute(text("INSERT INTO users (id, username, full_name_en, full_name_ar, password_hash, role) VALUES (1,'u','U','U','x','admin')"))
            cols = [c["name"] for c in inspect(eng).get_columns("payroll_bonuses")]
            self.assertIn("month", cols)
            with eng.begin() as conn:
                for _ in range(2):
                    conn.execute(text("INSERT INTO payroll_bonuses (user_id, month, amount) VALUES (1, '2026-10', 5)"))
            with self.assertRaises(RuntimeError) as ctx:
                run_closing_migration(eng)
            self.assertIn("duplicate", str(ctx.exception))
            self.assertIn("users.previous_role", missing_columns(eng))  # refused before any change
        finally:
            eng.dispose()


class SchemaGuardTests(unittest.TestCase):
    """The app refuses an out-of-date database at start instead of failing on the first query."""

    def setUp(self):
        Base.metadata.drop_all(bind=app_engine)
        with app_engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))
        Base.metadata.create_all(bind=app_engine)

    def tearDown(self):
        with app_engine.begin() as conn:
            conn.execute(text("DROP TABLE IF EXISTS alembic_version"))

    def test_current_untracked_database_starts(self):
        assert_schema_current()

    def test_missing_column_refuses_and_names_the_fix(self):
        with app_engine.begin() as conn:
            conn.execute(text("DROP INDEX IF EXISTS ix_leaves_user_id"))
            conn.execute(text("ALTER TABLE leaves DROP COLUMN hours"))
        with self.assertRaises(SchemaOutOfDate) as ctx:
            assert_schema_current()
        self.assertIn("leaves.hours", str(ctx.exception))
        self.assertIn("safe_upgrade", str(ctx.exception))

    def test_older_revision_refuses_and_head_starts(self):
        with app_engine.begin() as conn:
            conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL)"))
            conn.execute(text("INSERT INTO alembic_version VALUES ('0014_pharmacy_innovations')"))
        with self.assertRaises(SchemaOutOfDate):
            assert_schema_current()
        from app.core.schema_guard import _revisions
        with app_engine.begin() as conn:
            conn.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": _revisions(app_engine)[1]})
        assert_schema_current()


if __name__ == "__main__":
    unittest.main()
