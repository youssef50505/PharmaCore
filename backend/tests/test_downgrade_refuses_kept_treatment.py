"""0085 refuses to drop the VAT treatment columns while a row still carries a treatment the shop did not charge.

The drill that downgrades a copy of demo data (desktop/e2e/upgrade-drill.mjs) puts the copy back into the shape an
older release wrote before it downgrades, because an older install has no per-item treatment. This test is the other
half: it proves the guard itself, so the refusal is covered by a test rather than by the drill happening to trip it.
"""
import sys
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from app.core.database import Base  # noqa: E402
from app.models import Medicine  # noqa: E402

BELOW_0085 = "0084_supplier_credit_note_tax"


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


class DowngradeKeepsTheReason(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pharmacore_0085_"))
        self.engine = create_engine(f"sqlite:///{(self.tmp / 'guard.db').as_posix()}")
        c = cfg()
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.upgrade(c, "head")

    def tearDown(self):
        self.engine.dispose()

    def _downgrade(self):
        c = cfg()
        with self.engine.begin() as conn:
            c.attributes["connection"] = conn
            command.downgrade(c, BELOW_0085)

    def _add_medicine(self, treatment):
        with Session(self.engine) as db:
            db.add(Medicine(name_en="Guard Probe", name_ar="حارس", barcode="GRD1", purchase_price=10,
                            selling_price=20, min_stock=0, strips_per_box=1, tablets_per_strip=1,
                            tax_treatment=treatment))
            db.commit()

    def test_a_kept_treatment_stops_the_downgrade_and_names_the_row(self):
        self._add_medicine("exempt")
        with self.assertRaises(RuntimeError) as caught:
            self._downgrade()
        message = str(caught.exception)
        self.assertIn("Refusing to drop the VAT treatment columns", message)
        self.assertIn("Guard Probe", message)
        self.assertIn("(exempt/", message)
        # nothing was dropped: the columns are still there, so the reason the line was not taxed survives
        self.assertIn("tax_treatment", [c["name"] for c in inspect(self.engine).get_columns("medicines")])

    def test_once_the_rows_read_the_shop_rate_the_downgrade_goes_through(self):
        self._add_medicine("exempt")
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE medicines SET tax_treatment = 'shop', tax_reason_code = ''"))
        self._downgrade()
        self.assertNotIn("tax_treatment", [c["name"] for c in inspect(self.engine).get_columns("medicines")])
