"""Characterization of `sessions.enforce_session` - what the guard does today, not what it should do.

`enforce_session` is the auth guard a token carrying a `sid` claim passes through on every request,
and it had no test at all. These tests pin the current behaviour of its three outcomes (allow, refuse,
wrong state) so that any later change to it has to be a deliberate, visible change.

They describe; they do not bless. If one of them pins something that looks wrong, the fix is its own
change with its own issue, not an edit here.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_enforce_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'e.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.main import app  # noqa: E402,F401
from app.models import SystemSetting, User, WorkSession  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class EnforceSessionCharacterization(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        seed_database(self.db)
        self.user = self.db.query(User).filter(User.role == "admin").first()
        self.t0 = datetime(2026, 3, 10, 9, 0)
        S.reset_sweep_throttle()

    def tearDown(self):
        self.db.close()

    def _settings(self, **kw):
        vals = {"shared_device_mode": "true", "session_idle_lock_minutes": "10",
                "session_idle_grace_minutes": "2", "session_max_hours": "14"}
        vals.update(kw)
        for k, v in vals.items():
            self.db.merge(SystemSetting(key=k, value=v))
        self.db.commit()

    def _session(self, status="open", started=None, last=None, **kw):
        s = WorkSession(user_id=self.user.id, branch_id=self.user.branch_id, device_id="d1",
                        started_at=started or self.t0, last_activity_at=last or self.t0,
                        status=status, start_reason="login", **kw)
        self.db.add(s)
        self.db.commit()
        return s

    def _call(self, sid, now, lazy_sweep=True):
        """lazy_sweep=False silences the shared sweep, so only the guard's own checks decide.

        The guard runs `sweep` first, and sweep also closes idle sessions; with the sweep left on, an idle
        session is closed by sweep and the guard then refuses at its closed check without ever reaching its
        own idle branch. Both are pinned below, separately."""
        with mock.patch.object(S.clock, "now", return_value=now):
            if lazy_sweep:
                S.enforce_session(self.db, sid)
            else:
                with mock.patch.object(S, "sweep", lambda db, n: 0):
                    S.enforce_session(self.db, sid)

    # ---------- allow ----------
    def test_an_open_session_is_allowed_and_records_activity_after_twenty_seconds(self):
        s = self._session(last=self.t0)
        self._call(s.id, self.t0 + timedelta(seconds=25))
        self.db.refresh(s)
        self.assertEqual(s.last_activity_at, self.t0 + timedelta(seconds=25))
        self.assertEqual(s.status, "open")

    def test_activity_inside_twenty_seconds_is_not_written_again(self):
        s = self._session(last=self.t0)
        self._call(s.id, self.t0 + timedelta(seconds=5))
        self.db.refresh(s)
        self.assertEqual(s.last_activity_at, self.t0)

    def test_the_lazy_sweep_runs_at_most_once_every_thirty_seconds(self):
        s = self._session(last=self.t0)
        calls = []
        real_sweep = S.sweep

        def counting_sweep(db, now):
            calls.append(now)
            return real_sweep(db, now)

        with mock.patch.object(S, "sweep", counting_sweep):
            self._call(s.id, self.t0 + timedelta(seconds=31))
            self._call(s.id, self.t0 + timedelta(seconds=32))
            self._call(s.id, self.t0 + timedelta(seconds=62))
        self.assertEqual(len(calls), 2)

    # ---------- refuse ----------
    def test_a_closed_session_is_refused(self):
        s = self._session(status="closed")
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, self.t0 + timedelta(minutes=1))
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(str(ctx.exception.detail), "session_closed")

    def test_a_session_that_does_not_exist_is_refused_the_same_way(self):
        with self.assertRaises(ApiError) as ctx:
            self._call(999999, self.t0 + timedelta(minutes=1))
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(str(ctx.exception.detail), "session_closed")

    def test_a_locked_session_is_refused_with_its_own_code(self):
        s = self._session(status="locked")
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, self.t0 + timedelta(minutes=1))
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(str(ctx.exception.detail), "session_locked")

    # ---------- wrong state ----------
    def test_an_idle_session_past_the_lock_limit_is_closed_as_idle_timeout(self):
        self._settings()
        s = self._session(last=self.t0)
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, self.t0 + timedelta(minutes=30), lazy_sweep=False)
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(str(ctx.exception.detail), "session_closed")
        self.db.refresh(s)
        self.assertEqual(s.status, "closed")
        self.assertEqual(s.end_reason, "idle_timeout")
        self.assertEqual(s.counted_end, self.t0 + timedelta(minutes=2))  # last activity + grace
        self.assertFalse(bool(s.needs_review))

    def test_an_idle_session_past_the_max_hours_is_closed_as_forgotten_and_flagged(self):
        self._settings(session_max_hours="1")
        started = self.t0
        s = self._session(started=started, last=started + timedelta(minutes=90))
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, started + timedelta(minutes=120), lazy_sweep=False)
        self.assertEqual(ctx.exception.status_code, 401)
        self.db.refresh(s)
        self.assertEqual(s.status, "closed")
        self.assertEqual(s.end_reason, "forgotten")
        self.assertTrue(bool(s.needs_review))

    def test_the_guard_leaves_the_closing_to_the_sweep_when_the_sweep_is_due(self):
        """Same 401 either way, but on a due sweep the session is already closed before the guard looks at it."""
        self._settings()
        s = self._session(last=self.t0)
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, self.t0 + timedelta(minutes=30))
        self.assertEqual(str(ctx.exception.detail), "session_closed")
        self.db.refresh(s)
        self.assertEqual(s.status, "closed")
        self.assertEqual(s.end_reason, "idle_timeout")

    def test_idle_is_not_applied_when_shared_device_mode_is_off(self):
        self._settings(shared_device_mode="false")
        s = self._session(last=self.t0)
        self._call(s.id, self.t0 + timedelta(hours=5))
        self.db.refresh(s)
        self.assertEqual(s.status, "open")
        self.assertEqual(s.last_activity_at, self.t0 + timedelta(hours=5))


if __name__ == "__main__":
    unittest.main()
