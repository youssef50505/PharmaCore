"""`enforce_session` must refuse a session that belongs to another user, and refuse it without saying so.

Written red first: on the code before this change the guard takes no user at all, so the first test
fails before it can even assert the refusal. See issue #1845.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_owner_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'o.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.main import app  # noqa: E402,F401
from app.models import SystemSetting, User, WorkSession  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class EnforceSessionOwnership(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()
        seed_database(self.db)
        for k, v in {"shared_device_mode": "true", "session_idle_lock_minutes": "10",
                     "session_idle_grace_minutes": "2", "session_max_hours": "14"}.items():
            self.db.merge(SystemSetting(key=k, value=v))
        self.db.commit()
        self.owner = self.db.query(User).filter(User.username == "admin").first()
        self.other = self.db.query(User).filter(User.username == "pharmacist").first()
        self.t0 = datetime(2026, 3, 10, 9, 0)
        S.reset_sweep_throttle()

    def tearDown(self):
        self.db.close()

    def _session(self, user, last=None):
        s = WorkSession(user_id=user.id, branch_id=user.branch_id, device_id="d1",
                        started_at=self.t0, last_activity_at=last or self.t0, status="open", start_reason="login")
        self.db.add(s)
        self.db.commit()
        return s

    def _call(self, sid, user, now=None):
        with mock.patch.object(S.clock, "now", return_value=now or self.t0 + timedelta(seconds=25)):
            with mock.patch.object(S, "sweep", lambda db, n: 0):
                S.enforce_session(self.db, sid, user)

    def test_the_guard_takes_the_user_so_a_caller_cannot_forget_it(self):
        s = self._session(self.owner)
        with self.assertRaises(TypeError):
            S.enforce_session(self.db, s.id)  # no user: the guard cannot tell whose session this is

    def test_a_session_belonging_to_another_user_is_refused(self):
        s = self._session(self.owner)
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, self.other)
        self.assertEqual(ctx.exception.status_code, 401)

    def test_the_refusal_looks_exactly_like_a_session_that_does_not_exist(self):
        foreign = self._session(self.owner)
        with self.assertRaises(ApiError) as got_foreign:
            self._call(foreign.id, self.other)
        with self.assertRaises(ApiError) as got_missing:
            self._call(999999, self.other)
        self.assertEqual(got_foreign.exception.status_code, got_missing.exception.status_code)
        self.assertEqual(str(got_foreign.exception.detail), str(got_missing.exception.detail))

    def test_a_refused_session_is_not_touched_on_the_way_out(self):
        s = self._session(self.owner)
        with self.assertRaises(ApiError):
            self._call(s.id, self.other)
        self.db.refresh(s)
        self.assertEqual(s.last_activity_at, self.t0)
        self.assertEqual(s.status, "open")

    def test_the_owner_still_passes_and_activity_is_recorded(self):
        s = self._session(self.owner)
        self._call(s.id, self.owner)
        self.db.refresh(s)
        self.assertEqual(s.last_activity_at, self.t0 + timedelta(seconds=25))
        self.assertEqual(s.status, "open")

    def test_ownership_is_checked_before_the_locked_and_idle_states(self):
        """A locked session of another user must not reveal that it is locked."""
        s = self._session(self.owner)
        s.status = "locked"
        self.db.commit()
        with self.assertRaises(ApiError) as ctx:
            self._call(s.id, self.other)
        self.assertEqual(str(ctx.exception.detail), "session_closed")


if __name__ == "__main__":
    unittest.main()
