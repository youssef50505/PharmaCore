"""Payroll hours for a shift that is still running across a month end.

A night shift that starts on the last day of the month is still open when the owner locks that month in the
morning. The report used to close such a row at its scheduled end (06:00 the next morning), so the month was paid
for hours worked in the next one - and, once locked, the frozen payslip kept them while the next month counted the
same hours again from the split session rows.

Each test starts from a fresh database, so a leftover row or open transaction can never decide the result.

Run: python -m pytest tests/test_payroll_month_crossing_session.py -q
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mcross_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mcross.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core import clock  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402
from app.modules.hr.attendance_report_schemas import PayrollLockIn  # noqa: E402
from app.modules.hr.attendance_report_service import build_report, locked_snapshot, lock_payroll_month  # noqa: E402

NIGHT = "Night (22:00 - 06:00)"


class MonthCrossingSessionTests(unittest.TestCase):
    def setUp(self):
        self._real_now = clock.now
        engine.dispose()  # drop every pooled connection first: a previous test can never hold this one up
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        seed_database(self.db)
        self.owner = self.db.query(User).filter(User.username == "admin").first()
        self.u = self.db.query(User).filter(User.username == "cashier").first()
        self.u.shift_schedule = NIGHT
        self.u.salary = 8000.0
        self.u.is_active = True
        self.db.commit()

    def tearDown(self):
        clock.now = self._real_now
        self.db.rollback()
        self.db.close()

    # ------------------------------------------------------------------ helpers
    def _at(self, when: datetime):
        clock.now = lambda: when

    def _row(self, month: str) -> dict:
        rep = build_report(self.db, self.owner, month, None, 10)
        return next(e for e in rep["employees"] if e["user_id"] == self.u.id)

    # -------------------------------------------------------------------- tests
    def test_a_a_shift_still_running_pays_only_the_hours_worked_so_far(self):
        start = datetime(2026, 11, 19, 22, 0)
        S.open_session(self.db, self.u, "pc1", now=start)
        self.db.commit()
        self._at(datetime(2026, 11, 20, 3, 0))  # five hours in; the scheduled end is 06:00
        self.assertEqual(self._row("2026-11")["hours"], 5.0)

    def test_b_a_night_shift_across_the_month_end_keeps_only_this_month_hours(self):
        S.open_session(self.db, self.u, "pc1", now=datetime(2026, 11, 30, 22, 0))
        self.db.commit()
        self._at(datetime(2026, 12, 1, 3, 0))  # the November night shift is still running
        self.assertEqual(self._row("2026-11")["hours"], 2.0)

    def test_c_the_closed_shift_splits_at_midnight_so_both_months_add_up(self):
        s = S.open_session(self.db, self.u, "pc1", now=datetime(2026, 11, 30, 22, 0))
        self.db.commit()
        self._at(datetime(2026, 12, 1, 6, 0))
        S.close_session(self.db, s, "logout", at=datetime(2026, 12, 1, 6, 0))
        self.db.commit()
        self.assertEqual(self._row("2026-11")["hours"], 2.0)
        self.assertEqual(self._row("2026-12")["hours"], 6.0)

    def test_d_locking_the_month_freezes_the_hours_actually_worked_in_it(self):
        S.open_session(self.db, self.u, "pc1", now=datetime(2026, 11, 30, 22, 0))
        self.db.commit()
        self._at(datetime(2026, 12, 1, 3, 0))
        lock_payroll_month(PayrollLockIn(month="2026-11"), self.db, self.owner)
        snap = {e["user_id"]: e for e in locked_snapshot(self.db, "2026-11")}
        self.assertEqual(snap[self.u.id]["hours"], 2.0)


if __name__ == "__main__":
    unittest.main()
