"""Revision 0086 on an install that predates it: the column arrives with 0.00 on every row, and leaving takes a refusal.

The baseline revision builds its tables from the models, so a database upgraded from scratch already carries
`expenses.tax_amount` and 0086 has nothing to add. The install that needs the ALTER is the one that was already at 0085
when this revision shipped, which is what this drill builds: upgrade to 0085, drop the column, upgrade again.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expense_vat_mig_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'unused.db').as_posix()}")
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


def columns(engine, table: str) -> set:
    return {c["name"] for c in inspect(engine).get_columns(table)}


class ExpenseInputVatMigration(unittest.TestCase):
    def _at_0085(self, name: str):
        """A database that predates the revision: upgraded to 0085 with the column taken back off."""
        own = create_engine(f"sqlite:///{(TMP / name).as_posix()}")
        c = cfg()
        with own.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "0085_line_tax_treatment")
            conn.execute(text("ALTER TABLE expenses DROP COLUMN tax_amount"))
        self.assertNotIn("tax_amount", columns(own, "expenses"))
        return own, c

    def test_01_the_column_arrives_with_zero_on_every_old_row(self):
        own, c = self._at_0085("old_install.db")
        try:
            with own.begin() as conn:
                conn.execute(text("INSERT INTO expenses (branch_id, category, description, amount, payment_method) "
                                  "VALUES (1, 'rent', 'before the revision', 500, 'cash')"))
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            self.assertIn("tax_amount", columns(own, "expenses"))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT tax_amount FROM expenses")).scalar(), 0)
            with own.begin() as conn:
                # an insert that says nothing about the tax still works: the old rows were booked without one
                conn.execute(text("INSERT INTO expenses (branch_id, category, description, amount, payment_method) "
                                  "VALUES (1, 'rent', 'after the revision', 500, 'cash')"))
            with own.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT tax_amount FROM expenses "
                                                   "WHERE description = 'after the revision'")).scalar(), 0)
        finally:
            own.dispose()

    def test_02_a_downgrade_refuses_while_a_row_carries_a_tax(self):
        own, c = self._at_0085("refuse.db")
        try:
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "head")
            with own.begin() as conn:
                conn.execute(text("INSERT INTO expenses (branch_id, category, description, amount, tax_amount, payment_method) "
                                  "VALUES (1, 'utilities', 'electricity', 1140, 140, 'bank_transfer')"))
            with self.assertRaises(Exception) as cm:
                with own.begin() as conn:
                    c.attributes["connection"] = conn
                    command.downgrade(c, "0085_line_tax_treatment")
            self.assertIn("input VAT", str(cm.exception))
            self.assertIn("140", str(cm.exception))
            self.assertIn("tax_amount", columns(own, "expenses"), "nothing was dropped")
        finally:
            own.dispose()


if __name__ == "__main__":
    unittest.main()
