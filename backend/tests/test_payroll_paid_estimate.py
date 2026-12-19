"""After a payroll run, the profit and loss and the finance page stop estimating payroll for the employees it paid.

The run pays hours worked (salary / 208 per hour): 8 hours of a 4,160 salary is 160. The estimate used to keep deducting
the base salary minus whatever salaries were recorded, so a fully paid month still showed 4,000 of phantom payroll.
Employees the run has not paid stay estimated."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ppe_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ppe.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollPaidEstimateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        d = (clock.today().replace(day=1) - timedelta(days=1)).replace(day=10)
        cls.month, cls.first = d.strftime("%Y-%m"), d.replace(day=1)
        cls.last = (cls.first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        with SessionLocal() as db:
            seed_database(db)
            db.query(Attendance).delete()
            for u in db.query(User).all():
                u.salary = 0.0
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.shift_schedule = 4160.0, "09:00-17:00"
            start = datetime.combine(d, datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start, check_out=start + timedelta(hours=8),
                              shift_name="x", status="present", source="manual"))
            sh = db.query(User).filter(User.username == "shift").first()
            sh.salary = 1000.0  # no attendance rows: still paid the month's salary, not nothing
            db.commit()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _both(self):
        pl = self.c.get(f"/api/reports/profit-loss?month={self.month}", headers=self.h).json()
        fin = self.c.get(f"/api/finance/summary?date_from={self.first}&date_to={self.last}", headers=self.h).json()
        return pl["info"]["payroll_not_recorded"], fin

    def _unrecorded(self, fin):
        return fin["pnl"]["payroll_not_recorded"]

    def test_a_before_the_run_both_estimate_the_full_base_salaries(self):
        pl_unrec, fin = self._both()
        self.assertEqual(pl_unrec, 5160.0)
        self.assertEqual(self._unrecorded(fin), round(5160.0 * ((self.last - self.first).days + 1) / 30, 2))

    def test_b_after_the_run_only_the_unpaid_employee_is_estimated(self):
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h, json={"month": self.month, "note": ""}).status_code, 200)
        r = self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month, "payment_method": "bank_transfer"})
        # both salaried employees are paid now: the one with eight hours of attendance, and the one with no rows at
        # all, because a month's salary is paid for a month (it used to pay 160.00 and estimate the other 1000.00)
        self.assertEqual(r.json()["total_paid_now"], 1160.0)
        pl_unrec, fin = self._both()
        self.assertEqual(pl_unrec, 0.0)
        self.assertEqual(self._unrecorded(fin), 0.0)


class NotHiredYetTests(unittest.TestCase):
    """A month before an employee's hire date carries no payroll estimate for him (it used to deduct his full salary)."""

    @classmethod
    def setUpClass(cls):
        PayrollPaidEstimateTests.setUpClass()
        cls.c, cls.h = PayrollPaidEstimateTests.c, PayrollPaidEstimateTests.h
        cls.month, cls.first, cls.last = PayrollPaidEstimateTests.month, PayrollPaidEstimateTests.first, PayrollPaidEstimateTests.last

    def test_hired_after_the_month_is_not_estimated(self):
        with SessionLocal() as db:
            for u in db.query(User).all():
                u.salary = 0.0
            sh = db.query(User).filter(User.username == "shift").first()
            sh.salary = 1000.0
            sh.hire_date = self.last + timedelta(days=1)
            db.commit()
        pl = self.c.get(f"/api/reports/profit-loss?month={self.month}", headers=self.h).json()
        fin = self.c.get(f"/api/finance/summary?date_from={self.first}&date_to={self.last}", headers=self.h).json()
        self.assertEqual(pl["info"]["payroll_not_recorded"], 0.0)
        self.assertEqual(fin["pnl"]["payroll_not_recorded"], 0.0)
        with SessionLocal() as db:
            db.query(User).filter(User.username == "shift").first().hire_date = self.first
            db.commit()
        pl = self.c.get(f"/api/reports/profit-loss?month={self.month}", headers=self.h).json()
        self.assertEqual(pl["info"]["payroll_not_recorded"], 1000.0)


if __name__ == "__main__":
    unittest.main()
