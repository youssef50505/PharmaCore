"""A monthly-salaried employee who leaves mid-month, or starts mid-month, with no attendance rows is paid pro rata
from his salary for the days he was employed, and the sheet says it is pro rata with the day count. Isolated
temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_prorata_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pro.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402
from support import dec  # noqa: E402

MONTH = "2026-03"
FIRST, LAST = date(2026, 3, 1), date(2026, 3, 31)
SALARY = 5200.0


def scheduled(start: date, end: date) -> int:
    """Working days on a Friday-off schedule."""
    n, d = 0, start
    while d <= end:
        if d.weekday() != 4:
            n += 1
        d += timedelta(days=1)
    return n


class ProRataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            cls.leaver = db.query(User).filter(User.username == "cashier").first()
            cls.leaver.salary, cls.leaver.shift_schedule, cls.leaver.weekly_off = SALARY, "09:00-17:00", "friday"
            cls.leaver.is_active, cls.leaver.termination_date = False, date(2026, 3, 12)  # worked to the 12th, no rows
            cls.joiner = db.query(User).filter(User.username == "pharmacist").first()
            cls.joiner.salary, cls.joiner.shift_schedule, cls.joiner.weekly_off = SALARY, "09:00-17:00", "friday"
            cls.joiner.hire_date = date(2026, 3, 16)  # started on the 16th, no rows
            cls.full = db.query(User).filter(User.username == "inventory").first()
            cls.full.salary, cls.full.shift_schedule, cls.full.weekly_off = SALARY, "09:00-17:00", "friday"
            cls.full.created_at = datetime(2026, 3, 10)  # judged from the 10th: only the days he came are counted
            for day in (10, 11, 12):
                start = datetime(2026, 3, day, 9, 0)
                db.add(Attendance(user_id=cls.full.id, branch_id=cls.full.branch_id, work_date=date(2026, 3, day),
                                  check_in=start, check_out=start.replace(hour=17), shift_name="x", status="present", source="manual"))
            db.commit()
            cls.ids = {"leaver": cls.leaver.id, "joiner": cls.joiner.id, "full": cls.full.id}
            cls.month_days = scheduled(FIRST, LAST)
            cls.leaver_days = scheduled(FIRST, date(2026, 3, 12))
            cls.joiner_days = scheduled(date(2026, 3, 16), LAST)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def row(self, who):
        r = self.c.get(f"/api/attendance/report?month={MONTH}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return [e for e in r.json()["employees"] if e["user_id"] == self.ids[who]][0]

    def test_a_leaver_with_no_rows_is_paid_pro_rata_for_the_days_he_worked(self):
        e = self.row("leaver")
        self.assertTrue(e["pro_rata"])
        self.assertEqual((e["pro_rata_days"], e["pro_rata_scheduled_days"]), (self.leaver_days, self.month_days))
        self.assertEqual(e["regular_pay"], round(SALARY * self.leaver_days / self.month_days, 2))
        self.assertEqual(e["total_pay"], e["regular_pay"])
        self.assertEqual(e["hours"], 0.0)  # nothing was recorded: the pay comes from his salary, not from hours
        self.assertGreater(e["net_pay"], 0.0)
        self.assertEqual(e["absent_count"], 0)  # paid pro rata for the days he was employed: not listed as absent

    def test_a_new_hire_with_no_rows_is_paid_pro_rata_from_his_first_day(self):
        e = self.row("joiner")
        self.assertTrue(e["pro_rata"])
        self.assertEqual((e["pro_rata_days"], e["pro_rata_scheduled_days"]), (self.joiner_days, self.month_days))
        self.assertEqual(e["total_pay"], round(SALARY * self.joiner_days / self.month_days, 2))

    def test_an_employee_with_attendance_rows_is_paid_on_hours_exactly_as_before(self):
        e = self.row("full")
        self.assertFalse(e["pro_rata"])
        self.assertEqual(e["hours"], 24.0)
        self.assertEqual(e["total_pay"], round(e["hourly_rate"] * 24.0, 2))
        self.assertEqual(e["regular_pay"], e["total_pay"])

    def test_the_sheet_says_it_is_pro_rata_with_the_day_count(self):
        import io
        from openpyxl import load_workbook
        r = self.c.get(f"/api/payroll/payslips?month={MONTH}&fmt=xlsx&lang=en", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        head = rows[0]
        self.assertIn("Pay basis", head)
        mine = [x for x in rows[1:] if x[0] == "عمر خالد" or x[0] == "Omar Khaled"][0]
        self.assertEqual(mine[head.index("Pay basis")], f"Pro rata {self.leaver_days} of {self.month_days} days")
        self.assertEqual(mine[head.index("Regular pay")], round(SALARY * self.leaver_days / self.month_days, 2))

    def test_a_shift_manager_sees_no_pay_fields(self):
        r = self.c.get(f"/api/attendance/report?month={MONTH}", headers=self.h["shift"])
        self.assertTrue(all("total_pay" not in e and "pro_rata" not in e for e in r.json()["employees"]))

    def test_z_the_run_pays_the_pro_rata_leaver_once_and_the_month_adds_up(self):
        # last on purpose: locking freezes the month for every later read
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h["admin"], json={"month": MONTH, "note": ""}).status_code, 200)
        st = self.c.get(f"/api/payroll/run?month={MONTH}", headers=self.h["admin"]).json()
        due = {e["user_id"]: e["net_pay"] for e in st["employees"] if e["net_pay"] > 0}
        self.assertIn(self.ids["leaver"], due)
        self.assertEqual(due[self.ids["leaver"]], round(SALARY * self.leaver_days / self.month_days, 2))
        r = self.c.post("/api/payroll/run", headers=self.h["admin"], json={"month": MONTH, "payment_method": "bank_transfer"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["total_paid_now"], sum(due.values()), places=2)
        db = SessionLocal()
        try:
            from app.models import PayrollPayment
            pay = db.query(PayrollPayment).filter(PayrollPayment.month == MONTH, PayrollPayment.user_id == self.ids["leaver"]).all()
            self.assertEqual(len(pay), 1)  # paid once, not once per attendance day
            self.assertEqual(dec(pay[0].amount), dec(due[self.ids["leaver"]]))
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
