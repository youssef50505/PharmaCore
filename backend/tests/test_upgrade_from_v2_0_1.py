"""Upgrade drill: a real v2.0.1 database upgrades to the current head with its data intact.

v2.0.1 (the first published installer) shipped migrations up to 0023_value_check_constraints.
A pharmacy that installed it has data stamped at that revision; the desktop updater runs the
migrations forward. This pins the promise: upgrade to the v2.0.1 head, plant representative
rows, upgrade to the current head, and every row is still there with its values unchanged -
including the new SQLite trigger guards (0030) accepting old data that follows the rules.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_v201_drill_"))
DB = TMP / "v201.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

V201_HEAD = "0023_value_check_constraints"  # migration head inside the v2.0.1 installer


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class UpgradeFromV201Tests(unittest.TestCase):
    def test_v2_0_1_database_upgrades_to_head_keeping_data(self):
        own = create_engine(f"sqlite:///{DB.as_posix()}")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, V201_HEAD)
            # What a v2.0.1 pharmacy actually has: staff, customers with debt, expenses.
            with own.begin() as conn:
                conn.execute(text("INSERT INTO users (username, full_name_en, full_name_ar, password_hash, role, salary, token_version) "
                                  "VALUES ('v201owner', 'Owner', 'مالك', 'x', 'admin', 9000, 1)"))
                conn.execute(text("INSERT INTO customers (name_en, phone, debt_balance) VALUES ('v201cust', '01000000001', 12.5)"))
                conn.execute(text("INSERT INTO branches (name_en, name_ar, code, is_main) VALUES ('Main', 'الرئيسي', 'BR-MAIN-01', 1)"))
                conn.execute(text("INSERT INTO expenses (branch_id, category, description, amount) VALUES (1, 'rent', 'November rent', 4500)"))
            with own.begin() as conn:
                c2 = cfg()
                c2.attributes["connection"] = conn
                command.upgrade(c2, "head")
            with own.connect() as conn:
                version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
                self.assertEqual(version, ScriptDirectory.from_config(cfg()).get_current_head())
                self.assertEqual(conn.execute(text("SELECT salary FROM users WHERE username='v201owner'")).scalar(), 9000)
                self.assertEqual(conn.execute(text("SELECT debt_balance FROM customers WHERE name_en='v201cust'")).scalar(), 12.5)
                self.assertEqual(conn.execute(text("SELECT amount FROM expenses WHERE description='November rent'")).scalar(), 4500)
                # Tables the newer ERP modules added must exist now...
                for table in ("payroll_payments", "opening_balances", "accounting_period_closes", "sale_payments"):
                    self.assertEqual(conn.execute(text("SELECT count(*) FROM sqlite_master WHERE type='table' AND name=:t"), {"t": table}).scalar(), 1, table)
                # ...and the trigger guards (0030) must be in place on the upgraded file.
                triggers = {r[0] for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))}
                self.assertIn("ck_customers_debt_non_negative_ins", triggers)
        finally:
            own.dispose()


if __name__ == "__main__":
    unittest.main()
