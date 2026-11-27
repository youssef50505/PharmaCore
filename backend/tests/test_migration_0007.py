"""0007 supplier_payments.branch_id: backfill from the payer, stop on unmappable rows, reversible. SQLite copy."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mig5_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'app.db').as_posix()}"
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core.database import Base  # noqa: E402
from app import models  # noqa: E402,F401

PREV = "0006_register_missing_fks"


def cfg() -> Config:
    c = Config(str(BACKEND / "alembic.ini"))
    c.set_main_option("script_location", str(BACKEND / "migrations"))
    return c


def migrate(eng, rev, down=False):
    c = cfg()
    with eng.begin() as conn:
        c.attributes["connection"] = conn
        (command.downgrade if down else command.upgrade)(c, rev)


class Migration0007Tests(unittest.TestCase):
    def fresh(self, name, with_column):
        eng = create_engine(f"sqlite:///{(TMP / name).as_posix()}")
        Base.metadata.create_all(eng)
        with eng.begin() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
            conn.execute(text("DELETE FROM alembic_version"))
            conn.execute(text(f"INSERT INTO alembic_version VALUES ('{PREV}')"))
            if not with_column:
                conn.execute(text("DROP TABLE supplier_payments"))  # the layout before 0007
                conn.execute(text("CREATE TABLE supplier_payments (id INTEGER PRIMARY KEY, supplier_id INTEGER NOT NULL, purchase_order_id INTEGER, "
                                  "amount FLOAT NOT NULL, payment_method VARCHAR(40), reference_no VARCHAR(80), notes VARCHAR(255), "
                                  "paid_by INTEGER, session_id INTEGER, paid_at DATETIME)"))
        from sqlalchemy.orm import Session
        with Session(eng) as db:
            db.add_all([models.Branch(id=1, name_en="A", name_ar="أ", code="BA", is_main=True), models.Branch(id=2, name_en="B", name_ar="ب", code="BB"),
                        models.Supplier(id=1, name_en="S", name_ar="م")])
            db.flush()
            for uid, br in ((10, 1), (11, 2), (12, None)):
                db.add(models.User(id=uid, username=f"u{uid}", full_name_en="U", full_name_ar="م", password_hash="x", role="admin", branch_id=br))
            db.commit()
        return eng

    def add_payment(self, eng, pid, paid_by):
        cols = "id, supplier_id, amount, payment_method, paid_by" + (", branch_id" if "branch_id" in {c["name"] for c in inspect(eng).get_columns("supplier_payments")} else "")
        vals = f"{pid}, 1, 100, 'cash', {paid_by}" + (", NULL" if "branch_id" in cols else "")
        with eng.begin() as conn:
            conn.execute(text(f"INSERT INTO supplier_payments ({cols}) VALUES ({vals})"))

    def branches(self, eng):
        with eng.connect() as conn:
            return dict(conn.execute(text("SELECT id, branch_id FROM supplier_payments")).all())

    def test_backfills_from_payer_when_column_exists_or_not(self):
        for name, with_col in (("a.db", True), ("b.db", False)):
            eng = self.fresh(name, with_col)
            self.add_payment(eng, 1, 10)
            self.add_payment(eng, 2, 11)
            migrate(eng, "head")
            self.assertEqual(self.branches(eng), {1: 1, 2: 2}, name)
            eng.dispose()

    def test_stops_and_changes_nothing_when_a_row_cannot_be_mapped(self):
        for name, with_col in (("c.db", True), ("d.db", False)):
            eng = self.fresh(name, with_col)
            self.add_payment(eng, 1, 10)
            self.add_payment(eng, 2, 12)  # payer has no branch
            with self.assertRaises(Exception) as cm:
                migrate(eng, "head")
            self.assertIn("payment 2", str(cm.exception))
            cols = {c["name"] for c in inspect(eng).get_columns("supplier_payments")}
            self.assertEqual("branch_id" in cols, with_col)
            if with_col:
                self.assertEqual(self.branches(eng), {1: None, 2: None})
            with eng.connect() as conn:
                self.assertEqual(conn.execute(text("SELECT version_num FROM alembic_version")).scalar(), PREV)
            eng.dispose()

    def test_downgrade_drops_the_column_and_keeps_amounts(self):
        eng = self.fresh("e.db", True)
        self.add_payment(eng, 1, 10)
        migrate(eng, "head")
        migrate(eng, PREV, down=True)
        self.assertNotIn("branch_id", {c["name"] for c in inspect(eng).get_columns("supplier_payments")})
        with eng.connect() as conn:
            self.assertEqual(conn.execute(text("SELECT amount FROM supplier_payments")).scalar(), 100)
        migrate(eng, "head")  # and up again
        self.assertEqual(self.branches(eng), {1: 1})
        eng.dispose()


if __name__ == "__main__":
    unittest.main()
