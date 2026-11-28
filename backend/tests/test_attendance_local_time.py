"""Review: stored attendance times are naive wall-clock time in the pharmacy zone (app/clock.py).
A browser value with an offset must be converted to that zone, not to UTC."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attlocal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'al.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AttendanceLocalTimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            cls.day = clock.today() - timedelta(days=2)
            row = Attendance(user_id=u.id, branch_id=u.branch_id, work_date=cls.day,
                             check_in=datetime.combine(cls.day, time(9, 0)), check_out=None)
            db.add(row)
            db.commit()
            cls.row_id = row.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_offset_input_becomes_pharmacy_local_time(self):
        ci_utc = datetime.combine(self.day, time(8, 0), tzinfo=timezone.utc)
        co_utc = ci_utc + timedelta(hours=8)
        r = self.c.put(f"/api/attendance/{self.row_id}", json={"check_in": ci_utc.isoformat(), "check_out": co_utc.isoformat()}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            a = db.get(Attendance, self.row_id)
            self.assertEqual(a.check_in, clock.to_local_naive(ci_utc))
            self.assertEqual(a.check_out, clock.to_local_naive(co_utc))


if __name__ == "__main__":
    unittest.main()
