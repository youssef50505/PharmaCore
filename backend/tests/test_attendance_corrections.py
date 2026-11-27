"""Attendance corrections: owner/shift-manager fixes a recorded row; validated and audit logged."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'attc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, AuditLog, User  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import clock


class AttendanceCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()
            u = db.query(User).filter(User.username == "cashier").first()
            cls.day = clock.today() - timedelta(days=1)
            cls.row = Attendance(user_id=u.id, branch_id=u.branch_id, work_date=cls.day,
                                 check_in=datetime.combine(cls.day, time(9, 0)), check_out=None)
            db.add(cls.row)
            db.commit()
            cls.row_id = cls.row.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_correct_and_audit(self):
        out = datetime.combine(self.day, time(17, 0)).isoformat()
        r = self.c.put(f"/api/attendance/{self.row_id}", json={"check_out": out}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["open"])
        self.assertEqual(r.json()["hours"], 8.0)
        db = SessionLocal()
        try:
            log = db.query(AuditLog).filter(AuditLog.action == "ATTENDANCE_CORRECTED", AuditLog.entity_id == str(self.row_id)).first()
            self.assertIsNotNone(log)
        finally:
            db.close()

    def test_timezone_aware_input(self):
        # The browser sends ISO strings with an offset; they must be normalized to naive UTC.
        ci = f"{self.day.isoformat()}T09:00:00+02:00"
        co = f"{self.day.isoformat()}T18:30:00+02:00"
        r = self.c.put(f"/api/attendance/{self.row_id}", json={"check_in": ci, "check_out": co}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["hours"], 9.5)

    def test_validation(self):
        # check-out before check-in refused
        bad = datetime.combine(self.day, time(8, 0)).isoformat()
        r = self.c.put(f"/api/attendance/{self.row_id}", json={"check_in": datetime.combine(self.day, time(9, 0)).isoformat(), "check_out": bad}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        # future refused
        fut = (clock.now() + timedelta(days=1)).isoformat()
        r = self.c.put(f"/api/attendance/{self.row_id}", json={"check_out": fut}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        # unknown record
        self.assertEqual(self.c.put("/api/attendance/999999", json={"check_out": bad}, headers=self.h["admin"]).status_code, 404)
        # cashier cannot correct
        r = self.c.put(f"/api/attendance/{self.row_id}", json={"check_out": datetime.combine(self.day, time(17, 0)).isoformat()}, headers=self.h["cashier"])
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
