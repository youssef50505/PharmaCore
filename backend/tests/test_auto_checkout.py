import unittest
from datetime import date, datetime, time, timedelta

from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app
from app.models import Attendance, AuditLog, Notification, SystemSetting, User
from app.modules.platform.seed import seed_database
from app.core import clock


class AutoCheckoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.query(Notification).delete()
            db.commit()
            u = db.query(User).filter(User.username == "delivery").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            day = clock.today() - timedelta(days=1)
            cls.stale = Attendance(user_id=u.id, branch_id=u.branch_id, work_date=day,
                                   check_in=datetime.combine(day, time(9, 5)), check_out=None)
            # Dated tomorrow so it stays inside its shift window no matter what
            # time of day the suite runs (CI runs in UTC, evenings there are past 17:00).
            cls.fresh = Attendance(user_id=u.id, branch_id=u.branch_id, work_date=clock.today() + timedelta(days=1),
                                   check_in=clock.now(), check_out=None)
            db.add_all([cls.stale, cls.fresh])
            db.commit()
            cls.stale_id = cls.stale.id
            cls.fresh_id = cls.fresh.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _set(self, key, value):
        r = self.c.put("/api/settings", json={"settings": {key: value}}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_1_disabled_by_default(self):
        self._set("attendance_auto_checkout", "false")
        rows = self.c.get("/api/attendance", headers=self.h).json()
        stale = next(r for r in rows if r["id"] == self.stale_id)
        self.assertTrue(stale["open"])

    def test_2_closes_forgotten_at_shift_end(self):
        self._set("attendance_auto_checkout", "true")
        rows = self.c.get("/api/attendance", headers=self.h).json()
        stale = next(r for r in rows if r["id"] == self.stale_id)
        fresh = next(r for r in rows if r["id"] == self.fresh_id)
        self.assertFalse(stale["open"])
        self.assertTrue(stale["check_out"].endswith("17:00:00"))
        self.assertTrue(fresh["open"])  # a day still inside its shift window stays open
        db = SessionLocal()
        try:
            log = db.query(AuditLog).filter(AuditLog.action == "ATTENDANCE_AUTO_CHECKOUT", AuditLog.entity_id == str(self.stale_id)).first()
            self.assertIsNotNone(log)
            note = db.query(Notification).filter(Notification.category == "attendance").first()
            self.assertIsNotNone(note)
        finally:
            db.close()

    def test_3_overnight_shift_closes_next_day(self):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Evening (16:00 - 00:00)"
            day = clock.today() - timedelta(days=2)
            row = Attendance(user_id=u.id, branch_id=u.branch_id, work_date=day,
                             check_in=datetime.combine(day, time(16, 2)), check_out=None)
            db.add(row)
            db.commit()
            rid = row.id
        finally:
            db.close()
        self._set("attendance_auto_checkout", "true")
        self._set("attendance_auto_checkout_grace_min", "60")
        rows = self.c.get("/api/attendance", headers=self.h).json()
        closed = next(r for r in rows if r["id"] == rid)
        self.assertFalse(closed["open"])
        self.assertTrue(closed["check_out"].startswith((day + timedelta(days=1)).isoformat()))


if __name__ == "__main__":
    unittest.main()
