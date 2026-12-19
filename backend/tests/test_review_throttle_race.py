import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_thr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import login_throttle  # noqa: E402
from app.core import security  # noqa: E402
from app.core import database  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import LoginThrottle  # noqa: E402


class ThrottleRace(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def test_concurrent_first_failure_does_not_crash_or_lose_count(self):
        # The counter is one atomic UPDATE (issue #183). Simulate the race between our UPDATE matching
        # nothing and our INSERT: the first UPDATE reports rowcount 0, the row already exists (a concurrent
        # first failure created it), and the first commit fails with IntegrityError. The retry must count
        # our failure on top, atomically. (A real second writer cannot be used here: on SQLite the open
        # transaction would just lock the file.)
        import time as _time
        from sqlalchemy.exc import IntegrityError

        with database.SessionLocal() as setup_db:
            setup_db.add(LoginThrottle(key="race-key", failures=1, last_failure=_time.time()))
            setup_db.commit()

        orig = database.SessionLocal
        state = {"pending_raise": False, "raised": False}

        class Wrapper:
            def __call__(self_inner):
                s = orig()
                real_execute = s.execute
                real_commit = s.commit

                def execute(stmt, *a, **k):
                    if not state["raised"] and "UPDATE login_throttle" in str(stmt):
                        state["pending_raise"] = True
                        return mock.Mock(rowcount=0)  # row not visible yet
                    return real_execute(stmt, *a, **k)

                def commit():
                    if state["pending_raise"]:
                        state["pending_raise"] = False
                        state["raised"] = True
                        s.rollback()
                        raise IntegrityError("INSERT INTO login_throttle", {}, Exception("unique key"))
                    return real_commit()

                s.execute = execute
                s.commit = commit
                return s

        with mock.patch.object(database, "SessionLocal", Wrapper()):
            security.record_failed_login("race-key")
        self.assertEqual(state["raised"], True)
        self.assertEqual(security.failed_login_count("race-key"), 2)

    def test_sequential_failures_keep_counting(self):
        security.record_failed_login("seq-key")
        security.record_failed_login("seq-key")
        security.record_failed_login("seq-key")
        self.assertEqual(security.failed_login_count("seq-key"), 3)

    def test_secret_key_file_mode(self):
        if sys.platform == "win32":
            self.skipTest("POSIX 0o077 mode bits not enforced on Windows NTFS")
        f = security.DATA_DIR / ".secret_key"
        if f.exists():
            self.assertEqual(f.stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
