"""A salary can be paid inside the month it is earned in.

Some pharmacies pay on the last day and some pay after it, and a few pay in the middle. The run used to demand a locked
payroll month, so the only way to move salary money inside the month was a general expense: the profit and loss then read
it as "other expenses" instead of salaries, and the insurance and income tax withheld from the pay were never accrued on
2200/2210, so the statutory payables showed nothing owed on money that had already been withheld (#1319).

The expense is dated the day the money moved, never the month's last day while that day is still in the future: a ledger
entry dated tomorrow says cash left on a day that has not happened.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_mid_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Expense, PayrollMonthLock, PayrollPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollMidMonthPayment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.month = clock.today().strftime("%Y-%m")
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.shift_schedule = 4160.0, "09:00-17:00"
            start = datetime.combine(clock.today(), datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=clock.today(), check_in=start,
                              check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
            db.commit()
            cls.uid = u.id
        finally:
            db.close()
        cls.c = TestClient(app)
        tok = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {tok}"}

    def test_the_current_month_reads_before_its_last_day(self):
        r = self.c.get(f"/api/payroll/run?month={self.month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertFalse(body["locked"])
        row = next((e for e in body["employees"] if e["user_id"] == self.uid), None)
        self.assertIsNotNone(row, "the cashier is in the month's payroll")
        self.assertGreater(row["net_pay"], 0)

    def test_paying_inside_the_month_dates_the_expense_today_and_leaves_the_month_open(self):
        before = self.c.get(f"/api/payroll/run?month={self.month}", headers=self.h).json()
        due = {e["user_id"]: e["net_pay"] for e in before["employees"] if e["net_pay"] > 0}
        self.assertIn(self.uid, due)

        r = self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month, "payment_method": "bank_transfer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["paid_now"], len(due))

        db = SessionLocal()
        try:
            ex = db.query(Expense).filter(Expense.reference_no == f"PAY-{self.month}-{self.uid}").one()
            self.assertEqual(ex.expense_date, clock.today(), "the expense is dated the day the money moved")
            self.assertLessEqual(ex.expense_date, clock.today(), "never a future date")
            pay = db.query(PayrollPayment).filter(PayrollPayment.month == self.month, PayrollPayment.user_id == self.uid).one()
            self.assertIsNotNone(pay.paid_at)
            self.assertIsNone(db.get(PayrollMonthLock, self.month), "paying does not lock the month")
        finally:
            db.close()

        after = self.c.get(f"/api/payroll/run?month={self.month}", headers=self.h).json()
        row = next(e for e in after["employees"] if e["user_id"] == self.uid)
        self.assertTrue(row["paid"])
        self.assertFalse(after["locked"])
