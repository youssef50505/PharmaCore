"""Attendance report: lateness, early leave, absence, access."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_att_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'att.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.hr.api.attendance_report import parse_schedule, parse_weekly_off  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock
from support import login_headers  # noqa: E402


class AttendanceReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_parse(self):
        self.assertEqual(parse_schedule("Morning (09:00 - 17:00)"), (time(9, 0), time(17, 0)))
        self.assertEqual(parse_schedule("Night 21:30-06:00"), (time(21, 30), time(6, 0)))
        self.assertIsNone(parse_schedule("Flexible"))
        self.assertIsNone(parse_schedule("(25:00 - 17:00)"))
        self.assertEqual(parse_schedule("Evening (16:00 - 24:00)"), (time(16, 0), time(0, 0)))  # 24:00 = midnight
        self.assertIsNone(parse_schedule("(16:00 - 24:30)"))  # past midnight is not a time

    def test_list_total_count_header(self):
        """GET /api/attendance keeps its plain-array body; X-Total-Count carries the full scoped count."""
        today = clock.today()
        db = SessionLocal()
        try:
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            for i in range(3):
                d = today - timedelta(days=i + 1)
                db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d,
                                  check_in=datetime.combine(d, time(9, 0)), check_out=datetime.combine(d, time(17, 0))))
            a = db.query(User).filter(User.username == "admin").first()
            d = today - timedelta(days=1)
            db.add(Attendance(user_id=a.id, branch_id=a.branch_id or u.branch_id, work_date=d,
                              check_in=datetime.combine(d, time(9, 0)), check_out=datetime.combine(d, time(17, 0))))
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/attendance", headers=self.h["cashier"])
        self.assertEqual(r.status_code, 200)
        self.assertIsInstance(r.json(), list)  # body shape unchanged
        self.assertEqual(r.headers["X-Total-Count"], "3")  # the cashier's scoped count, not the page size
        r2 = self.c.get("/api/attendance?limit=2&offset=2", headers=self.h["cashier"])
        self.assertEqual(r2.headers["X-Total-Count"], "3")
        self.assertEqual(len(r2.json()), 1)
        r3 = self.c.get("/api/attendance", headers=self.h["admin"])
        self.assertEqual(r3.headers["X-Total-Count"], "4")  # the owner sees everyone

    def test_late_early_absent_and_access(self):
        today = clock.today()
        # a fixed past month so the result does not depend on the day the test runs
        y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.created_at = datetime(y - 1, 1, 1)
            db.query(Attendance).filter(Attendance.user_id == u.id).delete()
            uid, bid = u.id, u.branch_id
            d = date(y, m, 1)
            while d.weekday() in (4,):
                d += timedelta(days=1)
            d2 = d + timedelta(days=1)
            while d2.weekday() == 4:
                d2 += timedelta(days=1)
            # d: 40 minutes late, leaves 30 minutes early. d2: on time.
            db.add(Attendance(user_id=uid, branch_id=bid, work_date=d, check_in=datetime.combine(d, time(9, 40)),
                              check_out=datetime.combine(d, time(16, 30))))
            db.add(Attendance(user_id=uid, branch_id=bid, work_date=d2, check_in=datetime.combine(d2, time(8, 55)),
                              check_out=datetime.combine(d2, time(17, 5))))
            db.commit()
            dates = (d, d2)
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={y:04d}-{m:02d}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        row = next(e for e in r.json()["employees"] if e["user_id"] == uid)
        self.assertEqual(row["late_count"], 1)
        self.assertEqual(row["late_minutes"], 40)
        self.assertEqual(row["early_leave_count"], 1)
        self.assertEqual(row["early_leave_minutes"], 30)
        self.assertEqual(row["days_worked"], 2)
        import calendar
        working = sum(1 for k in range(1, calendar.monthrange(y, m)[1] + 1) if date(y, m, k).weekday() != 4)
        self.assertEqual(row["absent_count"], working - 2)
        self.assertNotIn(dates[0].isoformat(), row["absent_days"])
        # shift manager sees his branch only, cashier is refused
        self.assertEqual(self.c.get("/api/attendance/report", headers=self.h["shift"]).status_code, 200)
        self.assertEqual(self.c.get("/api/attendance/report", headers=self.h["cashier"]).status_code, 403)

    def _past_month(self):
        today = clock.today()
        return (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)

    def _workday(self, y, m, start=1, off=(4,)):
        d = date(y, m, start)
        while d.weekday() in off:
            d += timedelta(days=1)
        return d

    def test_overtime_counted_beyond_grace(self):
        y, m = self._past_month()
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.created_at = datetime(y - 1, 1, 1)
            db.query(Attendance).filter(Attendance.user_id == u.id).delete()
            d1 = self._workday(y, m, 1)      # 75 minutes overtime -> counted
            d2 = self._workday(y, m, 2)      # 5 minutes overtime -> within grace, not counted
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d1, check_in=datetime.combine(d1, time(9, 0)),
                              check_out=datetime.combine(d1, time(18, 15))))
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d2, check_in=datetime.combine(d2, time(9, 0)),
                              check_out=datetime.combine(d2, time(17, 5))))
            db.commit()
            uid = u.id
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={y:04d}-{m:02d}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        row = next(e for e in r.json()["employees"] if e["user_id"] == uid)
        self.assertEqual(row["overtime_count"], 1)
        self.assertEqual(row["overtime_minutes"], 75)
        self.assertEqual(row["overtime_days"], [{"date": d1.isoformat(), "minutes": 75}])

    def test_per_employee_weekly_off(self):
        y, m = self._past_month()
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.created_at = datetime(y - 1, 1, 1)
            u.weekly_off = "Sunday"
            db.query(Attendance).filter(Attendance.user_id == u.id).delete()
            db.commit()
            uid = u.id
        finally:
            db.close()
        import calendar
        r = self.c.get(f"/api/attendance/report?month={y:04d}-{m:02d}", headers=self.h["admin"])
        row = next(e for e in r.json()["employees"] if e["user_id"] == uid)
        sundays = sum(1 for k in range(1, calendar.monthrange(y, m)[1] + 1) if date(y, m, k).weekday() == 6)
        fridays = sum(1 for k in range(1, calendar.monthrange(y, m)[1] + 1) if date(y, m, k).weekday() == 4)
        working = calendar.monthrange(y, m)[1] - sundays
        # never checked in: absent on every working day except his Sundays off; Fridays count as workdays for him
        self.assertEqual(row["absent_count"], working)
        self.assertEqual(row["weekly_off"], "Sunday")
        absent = set(row["absent_days"])
        self.assertTrue(all(date.fromisoformat(d).weekday() != 6 for d in absent))
        self.assertTrue(any(date.fromisoformat(d).weekday() == 4 for d in absent) or fridays == 0)

    def test_parse_weekly_off_default_and_multi(self):
        self.assertEqual(parse_weekly_off(None), {4})
        self.assertEqual(parse_weekly_off(""), {4})
        self.assertEqual(parse_weekly_off("sunday"), {6})
        self.assertEqual(parse_weekly_off("Friday, Sunday"), {4, 6})
        self.assertEqual(parse_weekly_off("nonsense"), {4})

    def test_unclosed_checkout_capped_and_flagged(self):
        y, m = self._past_month()
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.created_at = datetime(y - 1, 1, 1)
            u.weekly_off = "Friday"
            db.query(Attendance).filter(Attendance.user_id == u.id).delete()
            d1 = self._workday(y, m, 1)
            # checked in 09:00, never checked out: hours cap at the 17:00 shift end, day flagged
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d1, check_in=datetime.combine(d1, time(9, 0)),
                              check_out=None))
            db.commit()
            uid = u.id
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={y:04d}-{m:02d}", headers=self.h["admin"])
        row = next(e for e in r.json()["employees"] if e["user_id"] == uid)
        self.assertEqual(row["hours"], 8.0)
        self.assertEqual(row["unclosed_days"], [d1.isoformat()])

    def test_unclosed_checkin_after_shift_end_counts_the_cap_not_zero(self):
        y, m = self._past_month()
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.created_at = datetime(y - 1, 1, 1)
            u.weekly_off = "Friday"
            db.query(Attendance).filter(Attendance.user_id == u.id).delete()
            d1 = self._workday(y, m, 1)
            # covered an evening after the scheduled end and forgot to check out: the day is capped
            # from the check-in (12h), not clamped back to the 17:00 schedule end as 0 hours
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d1, check_in=datetime.combine(d1, time(18, 0)),
                              check_out=None))
            db.commit()
            uid = u.id
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={y:04d}-{m:02d}", headers=self.h["admin"])
        row = next(e for e in r.json()["employees"] if e["user_id"] == uid)
        self.assertEqual(row["hours"], 12.0)
        self.assertEqual(row["unclosed_days"], [d1.isoformat()])

    def test_weekly_off_validation(self):
        db = SessionLocal()
        try:
            uid = db.query(User).filter(User.username == "assistant").first().id
        finally:
            db.close()
        r = self.c.put(f"/api/users/{uid}", json={"weekly_off": "Funday"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 422, r.text)
        r = self.c.put(f"/api/users/{uid}", json={"weekly_off": "saturday"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        users = self.c.get("/api/users", headers=self.h["admin"]).json()
        self.assertEqual(next(x for x in users if x["id"] == uid)["weekly_off"], "Saturday")


if __name__ == "__main__":
    unittest.main()
