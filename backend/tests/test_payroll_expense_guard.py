"""A payroll expense belongs to the payroll run: deleting or editing it would leave the month paid on the payroll
sheet and unpaid in the books, and a re-run pays nobody because the payment row still exists.

Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payexp_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payexp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Expense, PayrollPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollExpenseGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        d = (clock.today().replace(day=1) - timedelta(days=1)).replace(day=10)
        cls.month = d.strftime("%Y-%m")
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.shift_schedule = 4160.0, "09:00-17:00"
            # a month's salary is paid even with no attendance rows, so the rest of the demo staff carries no
            # salary in this fixture: otherwise six more pays land in the month under test
            db.query(User).filter(User.id != u.id).update({User.salary: 0.0}, synchronize_session=False)
            start = datetime.combine(d, datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start, check_out=start + timedelta(hours=8),
                              shift_name="x", status="present", source="manual"))
            db.commit()
            cls.uid = u.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}
        assert cls.c.post("/api/payroll/lock", headers=cls.h, json={"month": cls.month, "note": ""}).status_code == 200
        run = cls.c.post("/api/payroll/run", headers=cls.h, json={"month": cls.month, "payment_method": "bank_transfer"})
        assert run.status_code == 200, run.text
        db = SessionLocal()
        try:
            cls.expense_id = db.query(PayrollPayment).filter(PayrollPayment.month == cls.month, PayrollPayment.user_id == cls.uid).one().expense_id
            cls.paid = float(db.query(Expense).filter(Expense.id == cls.expense_id).one().amount)
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_payroll_expense_cannot_be_deleted(self):
        r = self.c.delete(f"/api/finance/expenses/{self.expense_id}", headers=self.h)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "payroll_expense_locked")
        db = SessionLocal()
        try:
            self.assertIsNotNone(db.query(Expense).filter(Expense.id == self.expense_id).first())  # still posted
            self.assertEqual(db.query(PayrollPayment).filter(PayrollPayment.month == self.month).count(), 1)
        finally:
            db.close()

    def test_the_payroll_expense_amount_cannot_be_changed(self):
        r = self.c.put(f"/api/finance/expenses/{self.expense_id}", headers=self.h,
                       json={"branch_id": 1, "category": "salaries", "description": "Payroll edit", "amount": 1.0,
                             "payment_method": "cash", "expense_date": clock.today().isoformat()})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "payroll_expense_locked")
        db = SessionLocal()
        try:
            self.assertAlmostEqual(float(db.query(Expense).filter(Expense.id == self.expense_id).one().amount), self.paid, places=2)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
