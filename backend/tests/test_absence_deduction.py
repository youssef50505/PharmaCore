"""The absence deduction, priced per rostered day and shown with its derivation.

Regular pay is the month's salary less the rostered days nobody attended, each day priced at the month's salary
divided by the days actually rostered in that month. The row carries the derivation - days in the month, rostered
days, which roster said so (the rota, or the employee's own weekly pattern when he has no rota rows), the day rate,
the days counted and the money - so an accountant can check the arithmetic without reading code. Hand-computed to
the piaster. Isolated temporary SQLite database."""
import calendar
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_absdeduct_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'abs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, RotaEntry, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

MONTH = "2026-03"
FIRST = date(2026, 3, 1)
LAST = date(2026, 3, 31)
DAYS_IN_MONTH = (LAST - FIRST).days + 1  # 31
ROTA_ABSENT = [date(2026, 3, 4), date(2026, 3, 10)]  # two Wednesdays/Tuesdays the cashier never came
PATTERN_ABSENT = [date(2026, 3, 12)]
HIRED = date(2026, 3, 16)


def weekdays(start=FIRST, end=LAST):
    """Every Monday-Friday in the range: what a rota of those five days covers."""
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def pattern_days(start=FIRST, end=LAST):
    """Every day in the range except Fridays: the weekly pattern a shop with a Friday off rosters."""
    out, d = [], start
    while d <= end:
        if d.weekday() != 4:
            out.append(d)
        d += timedelta(days=1)
    return out


def attend(db, user, days):
    for d in days:
        start = datetime.combine(d, datetime.min.time()).replace(hour=9)
        db.add(Attendance(user_id=user.id, branch_id=user.branch_id, work_date=d, check_in=start,
                          check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))


class AbsenceDeductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.query(RotaEntry).delete()
            cls.rota_user = db.query(User).filter(User.username == "cashier").first()
            cls.rota_user.salary, cls.rota_user.shift_schedule, cls.rota_user.weekly_off = 4160.0, "09:00-17:00", "friday"
            cls.rota_user.created_at = datetime(2026, 2, 1)  # on the books before the month
            cls.rota_user.hire_date = FIRST
            for wd in range(5):  # Monday to Friday, on the rota since before the month
                db.add(RotaEntry(user_id=cls.rota_user.id, weekday=wd, start_time="09:00", end_time="17:00",
                                 created_at=datetime(2026, 1, 20)))
            attend(db, cls.rota_user, [d for d in weekdays() if d not in ROTA_ABSENT])

            cls.pattern_user = db.query(User).filter(User.username == "pharmacist").first()
            cls.pattern_user.salary, cls.pattern_user.shift_schedule, cls.pattern_user.weekly_off = 5000.0, "09:00-17:00", "friday"
            cls.pattern_user.created_at = datetime(2026, 2, 1)
            cls.pattern_user.hire_date = FIRST
            attend(db, cls.pattern_user, [d for d in pattern_days() if d not in PATTERN_ABSENT])

            cls.new_user = db.query(User).filter(User.username == "assistant").first()
            cls.new_user.salary, cls.new_user.shift_schedule, cls.new_user.weekly_off = 2700.0, "09:00-17:00", "friday"
            cls.new_user.created_at = datetime(2026, 3, 16)
            cls.new_user.hire_date = HIRED  # hired halfway through: the days before it are nobody's roster
            attend(db, cls.new_user, pattern_days(HIRED, LAST))
            db.commit()
            cls.ids = {"rota": cls.rota_user.id, "pattern": cls.pattern_user.id, "new": cls.new_user.id}
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows(self):
        r = self.c.get(f"/api/attendance/report?month={MONTH}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return {e["user_id"]: e for e in r.json()["employees"]}

    def test_the_rota_prices_the_absent_days_and_the_row_carries_the_derivation(self):
        e = self.rows()[self.ids["rota"]]
        rostered = len(weekdays())
        self.assertEqual(e["absence_source"], "rota")
        self.assertEqual(e["absence_days_in_month"], DAYS_IN_MONTH)
        self.assertEqual(e["absence_rostered_days"], rostered)
        self.assertEqual(e["absence_day_rate"], round(4160.0 / rostered, 2))       # 4160 / 22 = 189.09
        self.assertEqual(e["absence_absent_days"], 2)
        self.assertEqual(e["absence_deduction"], round(round(4160.0 / rostered, 2) * 2, 2))  # 378.18

    def test_an_employee_with_no_rota_falls_back_to_his_own_weekly_pattern(self):
        e = self.rows()[self.ids["pattern"]]
        rostered = len(pattern_days())
        self.assertEqual(e["absence_source"], "weekly_pattern")
        self.assertEqual(e["absence_rostered_days"], rostered)                    # 27: every day but the Fridays
        self.assertEqual(e["absence_day_rate"], round(5000.0 / rostered, 2))      # 5000 / 27 = 185.19
        self.assertEqual(e["absence_absent_days"], 1)
        self.assertEqual(e["absence_deduction"], 185.19)

    def test_no_day_before_the_hire_date_is_rostered_or_charged(self):
        e = self.rows()[self.ids["new"]]
        rostered = len(pattern_days(HIRED, LAST))                                 # 14 days from the 16th
        self.assertEqual(e["absence_rostered_days"], rostered)
        self.assertEqual(e["absence_day_rate"], round(2700.0 / rostered, 2))      # 2700 / 14 = 192.86
        self.assertEqual(e["absence_absent_days"], 0)
        self.assertEqual(e["absence_deduction"], 0.0)

    def test_a_day_on_approved_leave_is_not_a_rostered_day(self):
        from app.models import Leave
        db = SessionLocal()
        try:
            db.add(Leave(user_id=self.ids["pattern"], branch_id=1, date_from=date(2026, 3, 18),
                         date_to=date(2026, 3, 18), kind="vacation", note="family"))
            db.commit()
        finally:
            db.close()
        try:
            e = self.rows()[self.ids["pattern"]]
            self.assertEqual(e["absence_rostered_days"], len(pattern_days()) - 1)
            self.assertEqual(e["absence_day_rate"], round(5000.0 / (len(pattern_days()) - 1), 2))
            self.assertEqual(e["absence_absent_days"], 1)  # the leave day is not charged as an absence
        finally:
            db = SessionLocal()
            try:
                db.query(Leave).filter(Leave.user_id == self.ids["pattern"]).delete()
                db.commit()
            finally:
                db.close()

    def test_the_month_length_is_the_calendar_month(self):
        self.assertEqual(DAYS_IN_MONTH, calendar.monthrange(2026, 3)[1])


if __name__ == "__main__":
    unittest.main()
