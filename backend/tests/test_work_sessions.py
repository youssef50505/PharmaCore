"""Work sessions (shared-device mode): open/close/switch, idle sweep, midnight split, attendance mirror."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sess_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sess.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402,F401
from app.models import Attendance, AuditLog, SystemSetting, User, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402


class WorkSessionTests(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        seed_database(self.db)
        self.db.query(Attendance).delete()
        self.db.commit()
        self.cashier = self.db.query(User).filter(User.username == "cashier").first()
        self.admin = self.db.query(User).filter(User.role == "admin").first()
        self.t0 = datetime(2026, 3, 10, 9, 0)

    def tearDown(self):
        self.db.close()

    def _mode(self, **kw):
        vals = {"shared_device_mode": "true"}
        vals.update(kw)
        for k, v in vals.items():
            self.db.merge(SystemSetting(key=k, value=v))
        self.db.commit()

    def rows(self, user):
        return self.db.query(Attendance).filter(Attendance.user_id == user.id).order_by(Attendance.id).all()

    def test_mode_defaults_off(self):
        self.assertFalse(S.shared_mode_on(self.db))
        self._mode()
        self.assertTrue(S.shared_mode_on(self.db))
        self.assertEqual(S.session_settings(self.db)["idle_lock_minutes"], 10)

    def test_open_close_mirrors_attendance_row(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        r = self.rows(self.cashier)  # still open: counts until now, so it spans days since t0
        self.assertEqual((r[0].source, r[0].session_id, r[0].check_in), ("session", s.id, self.t0))
        self.assertIsNone(r[-1].check_out)
        S.close_session(self.db, s, "logout", at=self.t0 + timedelta(hours=2))
        r = self.rows(self.cashier)
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0].check_out, self.t0 + timedelta(hours=2))
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, self.t0.date(), self.t0.date()), 120)

    def test_two_people_overlap_and_switch_in_one_step(self):
        a = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        b = S.open_session(self.db, self.admin, "pc2", now=self.t0 + timedelta(minutes=30))
        self.assertEqual(a.status, "open")
        self.assertEqual(b.status, "open")
        c = S.switch_session(self.db, self.cashier, self.admin, "pc1", now=self.t0 + timedelta(hours=1))
        self.db.refresh(a)
        self.assertEqual((a.status, a.end_reason), ("closed", "switch"))
        self.assertEqual((c.start_reason, c.device_id), ("switch", "pc1"))
        actions = [x.action for x in self.db.query(AuditLog).all()]
        self.assertIn("SESSION_SWITCHED", actions)

    def test_same_user_same_device_relogin_closes_previous(self):
        a = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        S.open_session(self.db, self.cashier, "pc1", now=self.t0 + timedelta(hours=1))
        self.db.refresh(a)
        self.assertEqual(a.status, "closed")
        self.assertEqual(len(self.db.query(WorkSession).filter(WorkSession.status == "open").all()), 1)

    def test_idle_sweep_counts_until_last_activity_plus_grace(self):
        self._mode()
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        S.touch(self.db, s, self.t0 + timedelta(minutes=30))
        n = S.sweep(self.db, now=self.t0 + timedelta(hours=3))
        self.assertEqual(n, 1)
        self.db.refresh(s)
        self.assertEqual(s.end_reason, "idle_timeout")
        self.assertEqual(s.counted_end, self.t0 + timedelta(minutes=32))
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, self.t0.date(), self.t0.date()), 32)

    def test_sweep_does_nothing_when_mode_off_or_active(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        self.assertEqual(S.sweep(self.db, now=self.t0 + timedelta(hours=5)), 0)
        self._mode()
        S.touch(self.db, s, self.t0 + timedelta(minutes=58))
        self.assertEqual(S.sweep(self.db, now=self.t0 + timedelta(minutes=60)), 0)

    def test_forgotten_logout_flagged_for_review(self):
        self._mode(session_max_hours="8")
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        S.touch(self.db, s, self.t0 + timedelta(hours=4))
        S.sweep(self.db, now=self.t0 + timedelta(hours=20))
        self.db.refresh(s)
        self.assertEqual((s.end_reason, s.needs_review), ("forgotten", True))
        self.assertEqual(s.counted_end, self.t0 + timedelta(hours=4, minutes=2))

    def test_midnight_crossing_splits_per_day(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=datetime(2026, 3, 10, 22, 0))
        S.close_session(self.db, s, "logout", at=datetime(2026, 3, 11, 2, 0))
        r = self.rows(self.cashier)
        self.assertEqual([(x.work_date, x.check_in.hour, x.check_out.hour) for x in r],
                         [(date(2026, 3, 10), 22, 0), (date(2026, 3, 11), 0, 2)])
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, date(2026, 3, 10), date(2026, 3, 10)), 120)
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, date(2026, 3, 11), date(2026, 3, 11)), 120)

    def test_end_exactly_at_midnight_has_no_zero_length_row_next_day(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=datetime(2026, 3, 10, 22, 0))
        S.close_session(self.db, s, "logout", at=datetime(2026, 3, 11, 0, 0))
        r = self.rows(self.cashier)
        self.assertEqual([(x.work_date, x.check_in.hour, x.check_out) for x in r], [(date(2026, 3, 10), 22, datetime(2026, 3, 11, 0, 0))])

    def test_lock_then_unlock_gap_not_counted(self):
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0)
        S.close_session(self.db, s, "lock", at=self.t0 + timedelta(hours=1), counted_end=self.t0 + timedelta(minutes=50))
        self.assertEqual(s.status, "locked")
        S.open_session(self.db, self.cashier, "pc1", "unlock", now=self.t0 + timedelta(hours=3))
        self.assertEqual(S.sessions_minutes(self.db, self.cashier.id, self.t0.date(), self.t0.date(), now=self.t0 + timedelta(hours=4)), 50 + 60)

    def test_manual_rows_untouched_and_close_is_idempotent(self):
        self.db.add(Attendance(user_id=self.cashier.id, branch_id=self.cashier.branch_id, work_date=self.t0.date(),
                               check_in=self.t0, check_out=self.t0 + timedelta(hours=1)))
        self.db.commit()
        s = S.open_session(self.db, self.cashier, "pc1", now=self.t0 + timedelta(hours=2))
        S.close_session(self.db, s, "logout", at=self.t0 + timedelta(hours=3))
        S.close_session(self.db, s, "logout", at=self.t0 + timedelta(hours=9))
        self.assertEqual([x.source for x in self.rows(self.cashier)], ["manual", "session"])
        self.assertEqual(s.counted_end, self.t0 + timedelta(hours=3))


if __name__ == "__main__":
    unittest.main()
