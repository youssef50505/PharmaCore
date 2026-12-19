"""Payroll run: pays the locked snapshot once, creates salaries expenses, is safe to repeat, respects the books' close."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_prun_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Expense, PayrollPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollRunTests(unittest.TestCase):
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
            start = datetime.combine(d, datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start, check_out=start + timedelta(hours=8),
                              shift_name="x", status="present", source="manual"))
            db.commit()
            cls.uid = u.id
        finally:
            db.close()
        cls.c = TestClient(app)
        tok = lambda n, p: {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": n, "password": p}).json()["access_token"]}
        cls.h, cls.cashier = tok("admin", "admin123"), tok("cashier", "cash123")

    def test_a_an_open_month_is_read_from_live_figures(self):
        """An open month can be read before its last day. It used to answer 409 payroll_month_not_locked, so the owner
        could not see what the month would pay, and the only way to move salary money inside the month was a general
        expense, which distorts the profit and loss and never accrues the withheld insurance and tax (#1319)."""
        st = self.c.get(f"/api/payroll/run?month={self.month}", headers=self.h)
        self.assertEqual(st.status_code, 200, st.text)
        self.assertFalse(st.json()["locked"], "an open month returns live figures, and says so")
        self.assertIn(self.uid, {e["user_id"] for e in st.json()["employees"]})

    def test_b_run_pays_once_and_is_safe_to_repeat(self):
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h, json={"month": self.month, "note": ""}).status_code, 200)
        st = self.c.get(f"/api/payroll/run?month={self.month}", headers=self.h).json()
        due = {e["user_id"]: e["net_pay"] for e in st["employees"] if e["net_pay"] > 0}
        # a locked month names what it still owes beside what it paid: the liability never vanishes from the report (#1319)
        self.assertTrue(st["locked"])
        self.assertGreater(st["unpaid_after_lock"], 0)
        self.assertEqual(float(st["unpaid_after_lock"]), float(st["unpaid_total"]))
        self.assertIn(self.uid, due)
        r = self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month, "payment_method": "bank_transfer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["paid_now"], len(due))
        self.assertAlmostEqual(r.json()["total_paid_now"], sum(due.values()), places=2)
        self.assertEqual(r.json()["unpaid_count"], 0)
        again = self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month}).json()
        self.assertEqual(again["paid_now"], 0)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(PayrollPayment).filter(PayrollPayment.month == self.month).count(), len(due))
            ex = db.query(Expense).filter(Expense.category == "salaries", Expense.reference_no == f"PAY-{self.month}-{self.uid}").one()
            self.assertEqual(ex.amount, due[self.uid])
            self.assertEqual(ex.expense_date.strftime("%Y-%m"), self.month)
        finally:
            db.close()

    def test_c_owner_only_method_check_and_closed_books(self):
        self.assertEqual(self.c.post("/api/payroll/run", headers=self.cashier, json={"month": self.month}).status_code, 403)
        self.assertEqual(self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month, "payment_method": "gold"}).status_code, 400)
        self.assertEqual(self.c.post("/api/payroll/run", headers=self.h, json={"month": "2026-13"}).status_code, 422)
        # closed in the books: the run is refused until the month is reopened
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={}).status_code, 200)
        self.assertEqual(self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month}).status_code, 409)
        self.assertEqual(self.c.post(f"/api/ledger/periods/{self.month}/reopen", headers=self.h, json={"reason": "test"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
