"""A locked payroll month must not move through the employee's own self-service button.

The owner's correction of an attendance row, a session correction and a leave all refuse a locked month with
409 `payroll_month_locked` (`app/modules/hr/payroll_lock.py`, rule 4). `toggle_my_attendance` writes the same
rows - check-in, check-out, and the reopen that clears `check_out` - and asked nothing, so the one path the
owner does not watch was the one path that could still move a month that was already paid.

The guard follows the row the branch writes: today, or yesterday's open night-shift row when a tap after
midnight closes it.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attlock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'attlock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Attendance, Branch, PayrollMonthLock, User  # noqa: E402
from app.modules.hr import attendance_service as svc  # noqa: E402

DAY = datetime(2026, 11, 20, 9, 0)


class AttendanceLockedMonthTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        b = Branch(name_en="Main", name_ar="الرئيسي", code="M1")
        self.db.add(b)
        self.db.flush()
        self.u = User(username="locked", password_hash=hash_password("locked12345"), full_name_en="Locked",
                      full_name_ar="مقفول", role="pharmacist", branch_id=b.id, shift_schedule="09:00-17:00")
        self.db.add(self.u)
        self.db.commit()

    def tearDown(self):
        self.db.close()
        engine.dispose()

    def _lock(self, month):
        self.db.add(PayrollMonthLock(month=month, locked_by=self.u.id, note="t"))
        self.db.commit()

    def _record(self, work_date, check_in, check_out=None):
        a = Attendance(user_id=self.u.id, branch_id=self.u.branch_id, work_date=work_date, check_in=check_in,
                       check_out=check_out, shift_name="x", status="present")
        self.db.add(a)
        self.db.commit()
        return a

    def _toggle(self, now=DAY):
        with patch("app.core.clock.now", return_value=now), \
                patch("app.core.clock.today", return_value=now.date()):
            return svc.toggle_my_attendance(self.db, self.u)

    def test_a_locked_month_refuses_the_self_service_check_in(self):
        self._lock("2026-11")
        with self.assertRaises(ApiError) as caught:
            self._toggle()
        self.assertEqual(caught.exception.status_code, 409)
        self.assertEqual(caught.exception.code, "payroll_month_locked")
        self.assertEqual(self.db.query(Attendance).count(), 0, "a refused tap must not leave a row behind")

    def test_a_locked_month_refuses_the_reopen_that_clears_the_check_out(self):
        self._lock("2026-11")
        rec = self._record(date(2026, 11, 20), datetime(2026, 11, 20, 8, 0), datetime(2026, 11, 20, 8, 30))
        with self.assertRaises(ApiError) as caught:
            self._toggle()
        self.assertEqual(caught.exception.code, "payroll_month_locked")
        self.db.refresh(rec)
        self.assertIsNotNone(rec.check_out, "the closed day keeps its check-out")

    def test_the_night_shift_check_out_is_refused_when_yesterdays_month_is_locked(self):
        self._lock("2026-10")
        rec = self._record(date(2026, 10, 31), datetime(2026, 10, 31, 22, 0))
        with self.assertRaises(ApiError) as caught:
            self._toggle(now=datetime(2026, 11, 1, 1, 0))
        self.assertEqual(caught.exception.code, "payroll_month_locked")
        self.db.refresh(rec)
        self.assertIsNone(rec.check_out, "the open night-shift row stays open")

    def test_an_unlocked_month_still_checks_in_checks_out_and_reopens(self):
        self.assertEqual(self._toggle()["action"], "checked_in")
        self.assertEqual(self._toggle(now=datetime(2026, 11, 20, 17, 0))["action"], "checked_out")
        self.assertEqual(self._toggle(now=datetime(2026, 11, 20, 17, 5))["action"], "reopened")


if __name__ == "__main__":
    unittest.main()
