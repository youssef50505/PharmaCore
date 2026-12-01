"""Attendance list/my-hours cap a forgotten check-out like the payroll report does, a night shift
check-out after midnight closes the open record, and the auto check-out never ends before the check-in."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attcap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'attcap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Attendance, Branch, SystemSetting, User  # noqa: E402
from app.modules.hr import attendance_service as svc  # noqa: E402

NOW = datetime(2026, 11, 20, 1, 0)  # a Friday night, one a.m.


class AttendanceNightCapTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        b = Branch(name_en="Main", name_ar="الرئيسي", code="M1")
        self.db.add(b)
        self.db.flush()
        self.u = User(username="night", password_hash=hash_password("night12345"), full_name_en="Night",
                      full_name_ar="ليلي", role="pharmacist", branch_id=b.id, shift_schedule="22:00-06:00")
        self.db.add(self.u)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        engine.dispose()

    def _rec(self, work_date: date, check_in: datetime, check_out=None):
        a = Attendance(user_id=self.u.id, branch_id=self.u.branch_id, work_date=work_date, check_in=check_in,
                       check_out=check_out, shift_name="x", status="present")
        self.db.add(a)
        self.db.commit()
        return a

    def test_forgotten_checkout_on_a_past_day_is_capped_at_12_hours(self):
        a = self._rec(date(2026, 11, 10), datetime(2026, 11, 10, 9, 0))
        with patch("app.core.clock.now", return_value=NOW):
            self.assertEqual(svc.hours(a), 12.0)

    def test_open_record_today_still_counts_until_now(self):
        a = self._rec(date(2026, 11, 20), datetime(2026, 11, 19, 23, 30))
        with patch("app.core.clock.now", return_value=NOW):
            self.assertEqual(svc.hours(a), 1.5)

    def test_toggle_after_midnight_closes_the_night_shift(self):
        a = self._rec(date(2026, 11, 19), datetime(2026, 11, 19, 22, 0))
        with patch("app.core.clock.now", return_value=NOW):
            out = svc.toggle_my_attendance(self.db, self.u)
        self.assertEqual(out["action"], "checked_out")
        self.db.refresh(a)
        self.assertEqual(a.check_out, NOW)
        self.assertEqual(self.db.query(Attendance).count(), 1)

    def test_stale_open_record_from_yesterday_does_not_swallow_a_new_check_in(self):
        self._rec(date(2026, 11, 19), datetime(2026, 11, 19, 8, 0))  # 17 hours ago: forgotten, not a night shift
        with patch("app.core.clock.now", return_value=NOW):
            out = svc.toggle_my_attendance(self.db, self.u)
        self.assertEqual(out["action"], "checked_in")
        self.assertEqual(self.db.query(Attendance).count(), 2)

    def test_auto_checkout_after_shift_end_closes_at_the_cap_not_at_zero_hours(self):
        self.u.shift_schedule = "09:00-17:00"
        self.db.add(SystemSetting(key=svc.AUTO_CHECKOUT_KEY, value="true"))
        a = self._rec(date(2026, 11, 19), datetime(2026, 11, 19, 23, 30))
        self.db.commit()
        # 6 hours in: the evening cover is still inside the 12-hour cap, nothing is closed yet
        with patch("app.core.clock.now", return_value=datetime(2026, 11, 20, 5, 30)):
            self.assertEqual(svc.sweep_auto_checkout(self.db), 0)
        # past cap + grace: closed at check-in + 12h, and never before the check-in
        with patch("app.core.clock.now", return_value=NOW + timedelta(days=1)):
            self.assertEqual(svc.sweep_auto_checkout(self.db), 1)
        self.db.refresh(a)
        self.assertEqual(a.check_out, datetime(2026, 11, 20, 11, 30))

    def test_auto_checkout_accepts_a_24_00_shift_end(self):
        self.u.shift_schedule = "Evening (16:00 - 24:00)"
        self.db.add(SystemSetting(key=svc.AUTO_CHECKOUT_KEY, value="true"))
        a = self._rec(date(2026, 11, 19), datetime(2026, 11, 19, 16, 0))
        self.db.commit()
        with patch("app.core.clock.now", return_value=datetime(2026, 11, 20, 3, 0)):  # past midnight + grace
            self.assertEqual(svc.sweep_auto_checkout(self.db), 1)
        self.db.refresh(a)
        self.assertEqual(a.check_out, datetime(2026, 11, 20, 0, 0))


if __name__ == "__main__":
    unittest.main()
