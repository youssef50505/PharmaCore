"""Report-query indexes exist on fresh databases and are added to existing ones by the
safe startup migration, which must stay idempotent."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_idx_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'idx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import inspect, text  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app.main import _apply_safe_sqlite_migrations  # noqa: E402

EXPECTED = {
    "sales": {"ix_sales_cashier_id", "ix_sales_status"},
    "sale_items": {"ix_sale_items_sale_id"},
    "attendance": {"ix_attendance_user_date"},
    "audit_logs": {"ix_audit_logs_action"},
    "expenses": {"ix_expenses_branch_id"},
    "leaves": {"ix_leaves_user_id"},
}


class IndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _indexes(self, table):
        return {ix["name"] for ix in inspect(engine).get_indexes(table)}

    def test_fresh_database_has_the_indexes(self):
        for table, names in EXPECTED.items():
            self.assertTrue(names <= self._indexes(table), f"{table}: missing {names - self._indexes(table)}")

    def test_migration_adds_them_to_an_old_database_and_is_idempotent(self):
        with engine.begin() as conn:
            for names in EXPECTED.values():
                for name in names:
                    conn.execute(text(f"DROP INDEX IF EXISTS {name}"))
        for table, names in EXPECTED.items():
            self.assertFalse(names & self._indexes(table), f"{table} still had indexes after the drop")
        _apply_safe_sqlite_migrations()
        _apply_safe_sqlite_migrations()  # second run must not fail
        for table, names in EXPECTED.items():
            self.assertTrue(names <= self._indexes(table), f"{table}: migration did not add {names - self._indexes(table)}")


if __name__ == "__main__":
    unittest.main()
