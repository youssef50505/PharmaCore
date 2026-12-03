"""A forgotten check-out on a past day shows the same hours on the attendance list, the hours-per-day screen and the
payroll report. The report caps it at the scheduled shift end (or 12 hours without a schedule, or when the check-in is
after the schedule end); the list and the daily hours used to cap at 12 hours only, so a 09:00-17:00 employee showed 12h
on screen and was paid 8h."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_unclosed_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'uc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Attendance, RotaEntry, User  # noqa: E402
from app.modules.hr.attendance_report_service import build_report  # noqa: E402
from app.modules.hr.attendance_service import attendance_row  # noqa: E402
from app.modules.hr.rota_service import compare_rows  # noqa: E402
from app.modules.hr.session_hours import daily_hours  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class UnclosedHoursAgreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _check(self, schedule, check_in_time, expected):
        day = clock.today() - timedelta(days=3)
        with SessionLocal() as db:
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = schedule
            u.weekly_off = ""
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=day,
                              check_in=datetime.combine(day, check_in_time), check_out=None, source="manual"))
            db.commit()
            admin = db.query(User).filter(User.username == "admin").first()
            month = f"{day.year:04d}-{day.month:02d}"
            row = next(r for r in build_report(db, admin, month, None, 0)["employees"] if r["user_id"] == u.id) \
                if "employees" in build_report(db, admin, month, None, 0) else None
            rep = row["hours"]
            a = db.query(Attendance).first()
            listed = attendance_row(a)["hours"]
            daily = daily_hours(db, [u], day, day)[0]["hours"]
            with SessionLocal() as db2:
                db2.add(RotaEntry(user_id=u.id, weekday=day.weekday(), start_time="09:00", end_time="17:00",
                                  created_at=datetime.combine(day - timedelta(days=30), time(8, 0))))
                db2.commit()
                cmp_ = next(r for r in compare_rows(db2, month)["employees"] if r["user_id"] == u.id)["actual_hours"]
                db2.query(RotaEntry).delete()
                db2.commit()
        self.assertEqual((rep, listed, daily, cmp_), (expected, expected, expected, expected))

    def test_schedule_end_caps_all_three(self):
        self._check("Morning (09:00 - 17:00)", time(9, 0), 8.0)

    def test_no_schedule_caps_at_twelve(self):
        self._check("", time(9, 0), 12.0)

    def test_check_in_after_schedule_end_caps_at_twelve(self):
        self._check("Morning (09:00 - 17:00)", time(18, 0), 12.0)


if __name__ == "__main__":
    unittest.main()
