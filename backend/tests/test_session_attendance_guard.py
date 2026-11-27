"""Session-mirrored attendance rows refuse manual correction (409); manual rows still correctable."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_session_guard_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'guard.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock


class SessionAttendanceGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            db.add(Attendance(user_id=2, branch_id=1, work_date=now.date(),
                              check_in=now - timedelta(hours=2), source="session", session_id=None))
            db.add(Attendance(user_id=2, branch_id=1, work_date=now.date(),
                              check_in=now - timedelta(hours=5), source="manual"))
            db.commit()
            rows = db.query(Attendance).order_by(Attendance.check_in).all()
            cls.manual_id, cls.session_id = rows[0].id, rows[1].id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_session_row_refused_with_409(self):
        r = self.c.put(f"/api/attendance/{self.session_id}",
                       json={"check_out": (clock.now() - timedelta(hours=1)).isoformat()},
                       headers=self.h)
        self.assertEqual(r.status_code, 409)
        self.assertIn("attendance_managed_by_sessions", r.json()["detail"])

    def test_manual_row_still_correctable(self):
        r = self.c.put(f"/api/attendance/{self.manual_id}",
                       json={"check_out": (clock.now() - timedelta(hours=4)).isoformat()},
                       headers=self.h)
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
