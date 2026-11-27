import unittest
from datetime import date, datetime, time, timedelta

from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Attendance, User
from app.seed import seed_database
from app import clock


class PayrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()
            u = db.query(User).filter(User.username == "delivery").first()
            u.salary = 5200.0  # hourly = 5200/208 = 25
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.overtime_limit_hours = 20.0
            u.overtime_multiplier = 1.5
            # 3 days x 10 hours this month = 30 hours -> 10 overtime
            for i in range(3):
                d = clock.today().replace(day=1) + timedelta(days=i)
                db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d,
                                  check_in=datetime.combine(d, time(9, 0)),
                                  check_out=datetime.combine(d, time(19, 0))))
            db.commit()
            cls.uid = u.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (un, pw) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": un, "password": pw})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _row(self, role="admin"):
        month = clock.today().strftime("%Y-%m")
        data = self.c.get(f"/api/attendance/report?month={month}", headers=self.h[role]).json()
        return next(e for e in data["employees"] if e["user_id"] == self.uid)

    def test_1_pay_math(self):
        e = self._row()
        self.assertEqual(e["hourly_rate"], 25.0)
        self.assertEqual(e["hours"], 30.0)
        self.assertEqual(e["overtime_paid_hours"], 10.0)
        self.assertEqual(e["regular_pay"], 500.0)          # 25 x 20
        self.assertEqual(e["overtime_pay"], 375.0)         # 25 x 1.5 x 10
        self.assertEqual(e["total_pay"], 875.0)

    def test_2_pay_hidden_from_shift_manager(self):
        e = self._row("shift")
        self.assertNotIn("total_pay", e)

    def test_3_defaults_and_no_limit(self):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.id == self.uid).first()
            u.overtime_limit_hours = None
            u.overtime_multiplier = None
            db.commit()
        finally:
            db.close()
        e = self._row()
        self.assertEqual(e["overtime_paid_hours"], 0.0)     # no limit set -> nothing counts as overtime yet
        self.assertEqual(e["overtime_multiplier"], 1.35)    # morning shift -> day default
        self.assertEqual(e["total_pay"], 750.0)             # 25 x 30


if __name__ == "__main__":
    unittest.main()
