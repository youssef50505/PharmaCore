"""Migration 0073: the cost basis is read off each movement row and written back, on SQLite as well as PostgreSQL.

The upgrade binds Decimal money values into its UPDATE. SQLite refuses to bind a Decimal, so the whole upgrade aborted
and the desktop drill could not start the engine: "Error binding parameter 1: type 'decimal.Decimal' is not supported".
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mig0073_"))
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


class MovementCostBasisMigrationTests(unittest.TestCase):
    def _db(self, name):
        return create_engine(f"sqlite:///{(TMP / name).as_posix()}")

    def test_the_basis_is_normalized_on_sqlite_and_the_migration_round_trips(self):
        own = self._db("basis0073.db")
        try:
            c = cfg()
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0072_count_line_loose_units")
                conn.execute(text(
                    "INSERT INTO medicines (name_en, name_ar, barcode, category, dosage_form, purchase_price, "
                    "selling_price, min_stock, strips_per_box, tablets_per_strip, is_active) "
                    "VALUES ('M', 'دواء', 'MV1', 'x', 'Tablet', 30, 60, 0, 3, 10, 1)"))
                mid = conn.execute(text("SELECT id FROM medicines WHERE barcode='MV1'")).scalar()
                conn.execute(text(
                    "INSERT INTO medicine_batches (medicine_id, branch_id, batch_number, expiry_date, quantity, "
                    "initial_quantity, loose_units, purchase_price, selling_price, status) "
                    "VALUES (:m, 1, 'MV1-B', '2030-01-01', 2, 2, 0, 30, 60, 'active')"), {"m": mid})
                bid = conn.execute(text("SELECT id FROM medicine_batches WHERE batch_number='MV1-B'")).scalar()
                conn.execute(text(
                    "INSERT INTO stock_movements (medicine_id, batch_id, branch_id, movement_type, quantity_change, "
                    "units_per_box, unit_cost, reference_type, reference_id, reason) "
                    "VALUES (:m, :b, 1, 'sale', -30, 30, 1, 'SALE', 1, 'per tablet')"), {"m": mid, "b": bid})
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.upgrade(c, "0073_movement_cost_basis")
                row = conn.execute(text(
                    "SELECT unit_cost, unit_cost_per_tablet, cost_basis FROM stock_movements")).one()
            self.assertAlmostEqual(float(row[0]), 30.0, places=2)   # lifted to the box price
            self.assertAlmostEqual(float(row[1]), 1.0, places=3)    # the tablet cost it was written with
            self.assertEqual(row[2], "box")
            with own.begin() as conn:
                c.attributes["connection"] = conn
                command.downgrade(c, "0072_count_line_loose_units")
                cols = {r[1] for r in conn.execute(text("PRAGMA table_info(stock_movements)"))}
            self.assertNotIn("cost_basis", cols)
            self.assertNotIn("unit_cost_per_tablet", cols)
        finally:
            own.dispose()


if __name__ == "__main__":
    unittest.main()
