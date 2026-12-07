"""0086 lets the medicine's own cost be unknown, and only that column.

Run against a schema shaped the way the column was before: `medicines.purchase_price` NOT NULL, and
`purchase_order_items.unit_cost` NOT NULL. The upgrade makes the first nullable and leaves the second alone, because a
purchase order line's cost is the liability itself (`po_received_value` builds what the pharmacy owes the supplier on
it) and a payable of an unknown amount is a hole in the books (#1868).

The downgrade has to put the column back to NOT NULL, which a NULL cannot survive: the rows are set to 0 first rather
than dropped.
"""
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic.migration import MigrationContext  # noqa: E402
from alembic.operations import Operations  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

import importlib  # noqa: E402

_0086 = importlib.import_module("migrations.versions.0086_unknown_medicine_cost")


def _nullable(engine, table, column):
    for c in inspect(engine).get_columns(table):
        if c["name"] == column:
            return c["nullable"]
    raise AssertionError(f"{table}.{column} is missing")


class UnknownCostMigrationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(f"sqlite:///{(Path(tempfile.mkdtemp()) / 'm.db').as_posix()}")
        with self.engine.begin() as conn:
            conn.execute(text("CREATE TABLE medicines (id INTEGER PRIMARY KEY, purchase_price NUMERIC(14,2) NOT NULL)"))
            conn.execute(text("CREATE TABLE purchase_order_items (id INTEGER PRIMARY KEY, unit_cost NUMERIC(14,2) NOT NULL)"))
            conn.execute(text("INSERT INTO medicines (id, purchase_price) VALUES (1, 52.0)"))
            conn.execute(text("INSERT INTO purchase_order_items (id, unit_cost) VALUES (1, 50.0)"))

    def _run(self, fn):
        with self.engine.begin() as conn:
            ctx = MigrationContext.configure(conn)
            with Operations.context(ctx):
                fn()

    def test_upgrade_frees_only_the_medicine_cost_and_keeps_every_stored_price(self):
        self.assertFalse(_nullable(self.engine, "medicines", "purchase_price"))
        self._run(_0086.upgrade)
        self.assertTrue(_nullable(self.engine, "medicines", "purchase_price"))
        self.assertFalse(_nullable(self.engine, "purchase_order_items", "unit_cost"))
        with self.engine.begin() as conn:
            self.assertEqual(conn.execute(text("SELECT purchase_price FROM medicines WHERE id=1")).scalar(), 52.0)
            self.assertEqual(conn.execute(text("SELECT unit_cost FROM purchase_order_items WHERE id=1")).scalar(), 50.0)

    def test_unknown_is_allowed_after_the_upgrade(self):
        self._run(_0086.upgrade)
        with self.engine.begin() as conn:
            conn.execute(text("INSERT INTO medicines (id, purchase_price) VALUES (2, NULL)"))

    def test_downgrade_turns_unknown_into_zero_instead_of_dropping_the_row(self):
        self._run(_0086.upgrade)
        with self.engine.begin() as conn:
            conn.execute(text("INSERT INTO medicines (id, purchase_price) VALUES (2, NULL)"))
        self._run(_0086.downgrade)
        self.assertFalse(_nullable(self.engine, "medicines", "purchase_price"))
        with self.engine.begin() as conn:
            self.assertEqual(conn.execute(text("SELECT purchase_price FROM medicines WHERE id=2")).scalar(), 0)
