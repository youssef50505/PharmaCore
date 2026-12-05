"""An absent day is priced on the payroll sheet: the day count, the scheduled hours it cost and the money, at the
same hourly rate as the pay. It is never subtracted a second time: an absent day carries no hours, so the pay
already leaves it out. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_absence_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'absence.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

MONTH = "2026-03"
FIRST, LAST = date(2026, 3, 1), date(2026, 3, 31)
ABSENT_DAY = date(2026, 3, 17)


def scheduled_days(start: date, end: date) -> list[date]:
    """Every day the employee was on a 09:00-17:00 schedule, Fridays off."""
    out, d = [], start
    while d <= end:
        if d.weekday() != 4:  # 4 = Friday
            out.append(d)
        d += timedelta(days=1)
    return out


class AbsencePricedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            cls.uid = db.query(User).filter(User.username == "cashier").first().id
            u = db.query(User).filter(User.id == cls.uid).one()
            u.salary, u.shift_schedule, u.weekly_off = 4160.0, "09:00-17:00", "friday"  # 4160 / 208 = 20.00 an hour
            u.created_at = datetime.combine(date(2026, 3, 10), datetime.min.time())  # judged from here, not from the 1st
            for d in scheduled_days(date(2026, 3, 10), LAST):
                if d == ABSENT_DAY:
                    continue
                start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                db.add(Attendance(user_id=cls.uid, branch_id=u.branch_id, work_date=d, check_in=start,
                                  check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
            db.commit()
            cls.worked_days = len(scheduled_days(date(2026, 3, 10), LAST)) - 1
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def row(self):
        r = self.c.get(f"/api/attendance/report?month={MONTH}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return [e for e in r.json()["employees"] if e["user_id"] == self.uid][0]

    def test_the_absent_day_is_priced_and_the_pay_already_leaves_it_out(self):
        e = self.row()
        self.assertEqual(e["absent_count"], 1)
        self.assertEqual(e["absent_days"], [ABSENT_DAY.isoformat()])
        self.assertEqual(e["absence_hours"], 8.0)          # one scheduled shift of 09:00-17:00
        self.assertEqual(e["absence_pay"], 160.0)          # 8 hours x 20.00
        # pay is for the days he came: 8 hours each, and the absent day adds nothing back
        self.assertEqual(e["hours"], 8.0 * self.worked_days)
        self.assertEqual(e["total_pay"], round(20.0 * 8 * self.worked_days, 2))
        # the absence is shown, not charged twice: net is gross minus the recorded deductions and nothing else
        self.assertEqual(e["net_pay"], round(e["total_pay"] + e.get("bonus_amount", 0) - e["advance_deduction"]
                                             - e["insurance_employee"] - e["income_tax"], 2))

    def test_an_employee_with_no_absence_is_priced_at_zero(self):
        db = SessionLocal()
        try:
            other = db.query(User).filter(User.username == "pharmacist").first()
            other.salary, other.shift_schedule, other.weekly_off = 4160.0, "09:00-17:00", "friday"
            # judged from the last day of the month only, and he came that day: nothing to price
            last_day = date(2026, 3, 31)
            other.created_at = datetime.combine(last_day, datetime.min.time())
            start = datetime.combine(last_day, datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=other.id, branch_id=other.branch_id, work_date=last_day, check_in=start,
                              check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
            db.commit()
            oid = other.id
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={MONTH}", headers=self.h)
        row = [e for e in r.json()["employees"] if e["user_id"] == oid][0]
        self.assertEqual((row["absent_count"], row["absence_hours"], row["absence_pay"]), (0, 0.0, 0.0))
        self.assertEqual(row["net_pay"], round(row["total_pay"] + row.get("bonus_amount", 0) - row["advance_deduction"]
                                              - row["insurance_employee"] - row["income_tax"], 2))

    def test_the_payroll_excel_shows_the_absence_money_as_its_own_column(self):
        import io
        from openpyxl import load_workbook
        r = self.c.get(f"/api/payroll/payslips?month={MONTH}&fmt=xlsx&lang=en", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        head = rows[0]
        self.assertIn("Absent pay (not earned)", head)  # appended after the old columns, none of them moved
        self.assertEqual(tuple(head[11:14]), ("Insurance", "Income tax", "Net pay"))
        mine = [x for x in rows[1:] if x[0] == "Omar Khaled" or x[0] == "عمر خالد"][0]
        self.assertEqual(mine[head.index("Absent pay (not earned)")], 160.0)
        self.assertEqual(mine[head.index("Net pay")], round(mine[head.index("Regular pay")] + mine[head.index("Overtime pay")]
                                                             + mine[head.index("Bonus")] - mine[head.index("Advance deduction")]
                                                             - mine[head.index("Insurance")] - mine[head.index("Income tax")], 2))
        col = head.index("Absent pay (not earned)")
        self.assertEqual(rows[-1][col], round(sum(x[col] for x in rows[1:-1]), 2))


if __name__ == "__main__":
    unittest.main()
