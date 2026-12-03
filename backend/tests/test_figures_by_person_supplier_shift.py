"""Two drawers can be open in one branch at the same time (one per register). Every cash figure of a drawer is read
through drawer_condition, which honours the shift a row is tagged with, so a row of the other drawer never counts.
figures_by_person read cash supplier payments by branch and time window only, so in a branch with two open drawers
the same payment landed in both per-person breakdowns while the drawer's own cash_supplier_payments counted it once:
the persons no longer added up to the drawer they belong to.

Found in the file-by-file pass (shift_read_model.py)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_figperson_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Branch, Shift, Supplier, SupplierPayment, User  # noqa: E402
from app.modules.pos.shift_read_model import figures_by_person, shift_figures  # noqa: E402


class FiguresByPersonSupplierTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        self.branch = Branch(name_en="Main", name_ar="الرئيسي", code="M1")
        self.db.add(self.branch)
        self.db.flush()
        self.owner = User(username="boss", password_hash=hash_password("boss12345678"), full_name_en="Boss",
                          full_name_ar="المالك", role="admin", branch_id=self.branch.id)
        self.db.add(self.owner)
        self.db.flush()
        opened = clock.now() - timedelta(hours=1)
        self.d1 = Shift(branch_id=self.branch.id, register_id=1, opened_by=self.owner.id, opened_at=opened,
                        opening_cash=0, status="open")
        self.d2 = Shift(branch_id=self.branch.id, register_id=2, opened_by=self.owner.id, opened_at=opened,
                        opening_cash=0, status="open")
        sup = Supplier(name_en="Ibnsina", name_ar="ابن سينا")
        self.db.add_all([self.d1, self.d2, sup])
        self.db.flush()
        # cash paid to the supplier out of drawer 2
        self.db.add(SupplierPayment(supplier_id=sup.id, amount=Decimal("100.00"), payment_method="cash",
                                    paid_by=self.owner.id, branch_id=self.branch.id, shift_id=self.d2.id,
                                    paid_at=clock.now() - timedelta(minutes=10)))
        self.db.commit()

    def tearDown(self):
        self.db.close()
        engine.dispose()

    def _person_supplier_total(self, shift):
        return sum((Decimal(str(r["cash_supplier_payments"])) for r in figures_by_person(self.db, shift)), Decimal("0"))

    def test_the_other_drawers_supplier_payment_is_not_charged_to_this_one(self):
        self.assertEqual(Decimal(str(shift_figures(self.db, self.d1)["cash_supplier_payments"])), Decimal("0"))
        self.assertEqual(Decimal(str(shift_figures(self.db, self.d2)["cash_supplier_payments"])), Decimal("100.00"))
        self.assertEqual(self._person_supplier_total(self.d1), Decimal("0"),
                         "drawer 1's per-person breakdown charged a supplier payment that came out of drawer 2")
        self.assertEqual(self._person_supplier_total(self.d2), Decimal("100.00"))


if __name__ == "__main__":
    unittest.main()
