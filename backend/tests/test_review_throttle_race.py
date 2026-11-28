import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_thr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 't.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import security  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import LoginThrottle  # noqa: E402


class ThrottleRace(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def test_concurrent_first_failure_does_not_crash_or_lose_count(self):
        # Simulate another request inserting the row after our get() saw nothing.
        orig = security.SessionLocal
        injected = {"done": False}

        class Wrapper:
            def __call__(self_inner):
                s = orig()
                g = s.get

                def get(model, key, *a, **k):
                    r = g(model, key, *a, **k)
                    if r is None and not injected["done"]:
                        injected["done"] = True
                        with orig() as other:
                            other.add(LoginThrottle(key=key, failures=1, last_failure=__import__("time").time()))
                            other.commit()
                    return r
                s.get = get
                return s

        with mock.patch.object(security, "SessionLocal", Wrapper()):
            security.record_failed_login("race-key")
        self.assertEqual(security.failed_login_count("race-key"), 2)

    def test_secret_key_file_mode(self):
        if sys.platform == "win32":
            self.skipTest("POSIX 0o077 mode bits not enforced on Windows NTFS")
        f = security.DATA_DIR / ".secret_key"
        if f.exists():
            self.assertEqual(f.stat().st_mode & 0o077, 0)


if __name__ == "__main__":
    unittest.main()
