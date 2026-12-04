"""Session/attendance edge cases: overnight splits, double check-in across devices,
missed check-out when the idle lock is disabled, and the live attendance mirror."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sessedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sessedge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402,F401
from app.models import Attendance, SystemSetting, User, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402


class SessionEdgeCaseTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        seed_database(self.db)
        self.db.query(Attendance).delete()
        self.db.commit()
        self.cashier = self.db.query(User).filter(User.username == "cashier").first()
        self.t0 = datetime(2026, 3, 10, 22, 0)  # 22:00, crosses midnight when it runs long

    def tearDown(self):
        self.db.close()

    def _mode(self, **kw):
        vals = {"shared_device_mode": "true"}
        vals.update(kw)
        for k, v in vals.items():
            self.db.merge(SystemSetting(key=k, value=v))
        self.db.commit()

    def rows(self, user):
        return self.db.query(Attendance).filter(Attendance.user_id == user.id).order_by(Attendance.work_date, Attendance.id).all()

    def open_sessions(self, user):
        return self.db.query(WorkSession).filter(WorkSession.user_id == user.id, WorkSession.status == "open").all()

    def test_a_missed_checkout_does_not_pay_for_the_whole_gap(self):
        """Closing the browser without logging out must not count the hours until the next sign-in.

        Outside shared-device mode nothing sweeps stale sessions, so the next login is what closes the old one.
        It used to close it at "now", which turned a forgotten logout at 22:30 into a shift ending at 09:00 the
        next morning: eleven hours on the attendance sheet and in payroll.
        """
        self._mode(shared_device_mode="false")
        s = S.open_session(self.db, self.cashier, "default", "login", now=self.t0)
        s.last_activity_at = self.t0 + timedelta(minutes=30)
        self.db.commit()
        S.open_session(self.db, self.cashier, "default", "login", now=self.t0 + timedelta(hours=11))
        self.db.commit()
        closed = self.db.query(WorkSession).filter(WorkSession.user_id == self.cashier.id, WorkSession.status == "closed").all()
        self.assertEqual(len(closed), 1, "the earlier session should have been closed by the next sign-in")
        counted = (closed[0].counted_end - closed[0].started_at).total_seconds() / 60
        self.assertLess(counted, 60, f"a missed check-out counted {counted:.0f} minutes of work")
        self.assertTrue(closed[0].needs_review, "a session closed hours after its last activity should be flagged for review")

    # --- overnight shifts -------------------------------------------------

    def test_overnight_closed_session_splits_minutes_per_day(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        end = self.t0 + timedelta(hours=8, minutes=30)  # 06:30 next day
        S.close_session(self.db, s, "logout", at=end)
        rows = self.rows(self.cashier)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0].work_date, rows[0].check_in, rows[0].check_out),
                         (self.t0.date(), self.t0, self.t0.replace(hour=0, minute=0) + timedelta(days=1)))
        self.assertEqual(rows[1].work_date, (self.t0 + timedelta(days=1)).date())
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, self.t0.date(), self.t0.date(), now=end), 120)
        day2 = (self.t0 + timedelta(days=1)).date()
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, day2, day2, now=end), 390)

    def test_overnight_open_session_counts_each_day_so_far(self):
        S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        now = self.t0 + timedelta(hours=3)  # 01:00 next day, still working
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, self.t0.date(), self.t0.date(), now=now), 120)
        day2 = (self.t0 + timedelta(days=1)).date()
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, day2, day2, now=now), 60)

    def test_two_midnights_ending_exactly_at_midnight_has_no_empty_third_day(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        end = (self.t0 + timedelta(days=2)).replace(hour=0, minute=0)  # 00:00 two days later
        S.close_session(self.db, s, "logout", at=end)
        rows = self.rows(self.cashier)
        self.assertEqual(len(rows), 2)
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, rows[0].work_date, rows[0].work_date, now=end), 120)
        mid = self.t0.date() + timedelta(days=1)
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, mid, mid, now=end), 24 * 60)

    def test_zero_length_session_is_one_row_zero_minutes(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        S.close_session(self.db, s, "logout", at=self.t0)
        rows = self.rows(self.cashier)
        self.assertEqual(len(rows), 1)
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, self.t0.date(), self.t0.date(), now=self.t0), 0)

    # --- double check-in ---------------------------------------------------

    def test_second_session_on_another_device_closes_the_first(self):
        """Double check-in on two devices must never count one person twice."""
        self._mode()
        S.open_session(self.db, self.cashier, "register-1", now=self.t0)
        S.open_session(self.db, self.cashier, "register-2", reason="unlock", now=self.t0 + timedelta(minutes=5))
        open_now = self.open_sessions(self.cashier)
        self.assertEqual(len(open_now), 1)
        self.assertEqual(open_now[0].device_id, "register-2")
        first = self.db.query(WorkSession).filter(WorkSession.device_id == "register-1").one()
        self.assertEqual(first.status, "closed")
        self.assertEqual(first.counted_end, self.t0 + timedelta(minutes=5))

    def test_second_session_same_device_still_closes_previous(self):
        self._mode()
        S.open_session(self.db, self.cashier, "register-1", now=self.t0)
        S.open_session(self.db, self.cashier, "register-1", now=self.t0 + timedelta(minutes=5))
        self.assertEqual(len(self.open_sessions(self.cashier)), 1)

    # --- missed check-out ---------------------------------------------------

    def test_missed_checkout_swept_when_idle_lock_disabled(self):
        """With the idle lock off (0) a forgotten session must still be swept once it has been
        silent longer than session_max_hours; otherwise it would count unlimited hours."""
        self._mode(session_idle_lock_minutes="0", session_max_hours="14", session_idle_grace_minutes="2")
        started = self.t0 - timedelta(hours=15)
        s = S.open_session(self.db, self.cashier, "pc1", now=started)
        s.last_activity_at = started + timedelta(minutes=30)  # went home 14.5h ago
        self.db.commit()
        n = S.sweep(self.db, self.t0)
        self.db.refresh(s)
        self.assertEqual(n, 1)
        self.assertEqual(s.status, "closed")
        self.assertEqual(s.end_reason, "forgotten")
        self.assertTrue(s.needs_review)
        self.assertEqual(s.counted_end, started + timedelta(minutes=32))

    def test_active_worker_not_swept_when_idle_lock_disabled(self):
        """Idle lock off must not cap someone genuinely working past max_hours."""
        self._mode(session_idle_lock_minutes="0", session_max_hours="14")
        started = self.t0 - timedelta(hours=16)
        s = S.open_session(self.db, self.cashier, "pc1", now=started)
        s.last_activity_at = self.t0 - timedelta(minutes=3)  # active right now
        self.db.commit()
        n = S.sweep(self.db, self.t0)
        self.db.refresh(s)
        self.assertEqual(n, 0)
        self.assertEqual(s.status, "open")

    # --- live attendance mirror ----------------------------------------------

    def test_mirror_follows_an_open_session_past_midnight(self):
        """Reports read the Attendance mirror, so an open session that crosses midnight must
        get today's row without waiting for checkout."""
        self._mode()
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        self.assertEqual(len(self.rows(self.cashier)), 1)  # just the opening day row
        S.touch(self.db, s, now=self.t0 + timedelta(hours=3))  # heartbeat at 01:00 next day
        rows = self.rows(self.cashier)
        self.assertEqual([r.work_date for r in rows], [self.t0.date(), self.t0.date() + timedelta(days=1)])
        self.assertEqual(rows[0].check_out, self.t0.replace(hour=0, minute=0) + timedelta(days=1))
        self.assertIsNone(rows[1].check_out)  # today still open


if __name__ == "__main__":
    unittest.main()
