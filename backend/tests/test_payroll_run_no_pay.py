"""Payroll run: an unpaid employee whose installments leave nothing to pay is listed, not hidden. Nothing is paid for
them and nothing is carried forward (owner decision, issue 447). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_prunnp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Expense, PayrollPayment, User  # noqa: E402
from app.modules.hr import payroll_run  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SNAP = [
    {"user_id": 1, "name_en": "Paid", "name_ar": "a", "total_pay": 1000, "bonus_amount": 0, "advance_deduction": 200, "branch_id": None},
    {"user_id": 2, "name_en": "Zero", "name_ar": "b", "total_pay": 500, "bonus_amount": 0, "advance_deduction": 500, "branch_id": None},
    {"user_id": 3, "name_en": "Over", "name_ar": "c", "total_pay": 500, "bonus_amount": 50, "advance_deduction": 800, "branch_id": None},
]


class PayrollNoPayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()

    def test_unpayable_employees_are_listed_and_nothing_is_paid_for_them(self):
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            ids = [u.id for u in db.query(User).order_by(User.id).limit(3).all()]
            snap = [{**r, "user_id": ids[i], "branch_id": admin.branch_id} for i, r in enumerate(SNAP)]
            before = db.query(Expense).filter(Expense.category == "salaries").count()
            with mock.patch.object(payroll_run, "locked_snapshot", return_value=snap):
                st = payroll_run.run_status(db, "2026-01")
                self.assertEqual((st["unpaid_count"], st["unpaid_total"]), (1, 800.0))
                self.assertEqual(st["no_pay_count"], 2)
                self.assertEqual([(x["user_id"], x["net_pay"]) for x in st["no_pay_employees"]], [(ids[1], 0.0), (ids[2], -250.0)])
                out = payroll_run.run_payroll(db, admin, "2026-01", "cash", admin.branch_id)
                self.assertEqual((out["paid_now"], out["total_paid_now"], out["unpaid_count"]), (1, 800.0, 0))
                self.assertEqual(out["no_pay_count"], 2)  # the month is not finished while they are unresolved
                self.assertEqual(db.query(PayrollPayment).count(), 1)
                self.assertEqual(db.query(Expense).filter(Expense.category == "salaries").count(), before + 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
