"""Money columns are exact NUMERIC: the model declares them, the migration rounds float noise and rolls back. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_money_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'money.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import Float, Numeric, create_engine, text  # noqa: E402

from app.database import Base, engine  # noqa: E402
from app import models  # noqa: E402,F401
import importlib.util  # noqa: E402

spec = importlib.util.spec_from_file_location("m0003", BACKEND / "migrations/versions/0011_money_numeric.py")
m0003 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m0003)


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class MoneyNumericTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_every_listed_money_column_is_numeric_in_the_models(self):
        for table, col, scale in m0003.COLUMNS:
            typ = Base.metadata.tables[table].c[col].type
            self.assertIsInstance(typ, Numeric, f"{table}.{col}")
            self.assertFalse(isinstance(typ, Float), f"{table}.{col}")
            self.assertEqual(typ.scale, scale, f"{table}.{col}")

    def test_float_columns_left_are_not_ours(self):
        """Medicines, stock, sales and customers money columns stay Float until their owner converts them
        (docs/teammate-handoff.md). Nothing else may stay Float."""
        left = {f"{t.name}.{c.name}" for t in Base.metadata.tables.values() for c in t.columns if isinstance(c.type, Float)}
        teammate_tables = ("medicines.", "medicine_batches.", "stock_movements.", "purchase_order_items.", "customers.", "sales.", "sale_items.", "sale_returns.", "sale_return_items.")
        not_money = {"leaves.hours", "login_throttle.last_failure", "revoked_tokens.expires_at", "users.overtime_limit_hours", "users.overtime_multiplier"}
        stray = [c for c in left if c not in not_money and not c.startswith(teammate_tables)]
        self.assertEqual(stray, [])

    def test_migration_rounds_noise_and_rolls_back(self):
        own = create_engine(f"sqlite:///{(TMP / 'old.db').as_posix()}")
        c = cfg()
        try:
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0010_revoked_tokens")
                conn.execute(text("INSERT INTO suppliers (id, name_en, name_ar, balance_due) VALUES (1, 'S', 'S', 12.299999999999999)"))
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT balance_due FROM suppliers WHERE id=1")).scalar(), 12.3)
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.downgrade(c, "0010_revoked_tokens")
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT balance_due FROM suppliers WHERE id=1")).scalar(), 12.3)
        finally:
            own.dispose()


if __name__ == "__main__":
    unittest.main()
