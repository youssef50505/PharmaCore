"""'End my work' from the lock screen: logging out of a locked session must not count the locked time."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_endwork_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ew.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import SystemSetting, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


class EndWorkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").delete()
            db.add(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_logout_from_the_lock_screen_keeps_the_counted_end(self):
        r = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        sid = r.json()["session"]["id"]
        # the person was last active 3 minutes ago, then the screen locked
        last = (clock.now() - timedelta(minutes=3)).isoformat()
        self.assertEqual(self.c.post("/api/sessions/lock", json={"last_activity_at": last}, headers=h).json()["status"], "locked")
        db = SessionLocal()
        try:
            s = db.get(WorkSession, sid)
            s.ended_at = clock.now() - timedelta(minutes=2)  # lock happened 2 minutes ago
            before = s.counted_end
            db.commit()
        finally:
            db.close()
        out = self.c.post("/api/auth/logout", headers=h)
        self.assertEqual(out.status_code, 200, out.text)
        db = SessionLocal()
        try:
            s = db.get(WorkSession, sid)
            self.assertEqual(s.status, "closed")
            self.assertEqual(s.end_reason, "lock")  # the lock already ended the counted time; logout only finishes it
            self.assertEqual(s.counted_end, before)  # not extended to "now"
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
