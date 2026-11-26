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

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.routers.attendance_report import parse_schedule  # noqa: E402
from app.seed import seed_database  # noqa: E402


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
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_parse(self):
        self.assertEqual(parse_schedule("Morning (09:00 - 17:00)"), (time(9, 0), time(17, 0)))
        self.assertEqual(parse_schedule("Night 21:30-06:00"), (time(21, 30), time(6, 0)))
        self.assertIsNone(parse_schedule("Flexible"))
        self.assertIsNone(parse_schedule("(25:00 - 17:00)"))

    def test_late_early_absent_and_access(self):
        today = date.today()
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


if __name__ == "__main__":
    unittest.main()
