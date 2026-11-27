"""Leave records: CRUD, access rules, and absence exclusion in the attendance report."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_leave_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'leave.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Leave, User  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import clock


class LeaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.query(Leave).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _uid(self, username):
        db = SessionLocal()
        try:
            return db.query(User).filter(User.username == username).first().id
        finally:
            db.close()

    def test_crud_and_validation(self):
        uid = self._uid("cashier")
        today = clock.today()
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today), "date_to": str(today + timedelta(days=2)), "kind": "vacation", "note": "family"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        lid = r.json()["id"]
        self.assertEqual(r.json()["days"], 3)
        # overlap refused
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today + timedelta(days=1)), "date_to": str(today + timedelta(days=4)), "kind": "sick"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        # bad kind, reversed dates refused
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today + timedelta(days=10)), "date_to": str(today + timedelta(days=11)), "kind": "party"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today + timedelta(days=11)), "date_to": str(today + timedelta(days=10)), "kind": "sick"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        # list filtered by user, then delete
        rows = self.c.get(f"/api/leaves?user_id={uid}", headers=self.h["admin"]).json()
        self.assertEqual([x["id"] for x in rows], [lid])
        r = self.c.delete(f"/api/leaves/{lid}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.c.get(f"/api/leaves?user_id={uid}", headers=self.h["admin"]).json(), [])
        # cashier cannot read or write leaves
        self.assertEqual(self.c.get("/api/leaves", headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today), "date_to": str(today), "kind": "sick"}, headers=self.h["cashier"]).status_code, 403)

    def test_permission_is_partial_day(self):
        uid = self._uid("assistant")
        today = clock.today()
        # permission needs hours and a single day
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today), "date_to": str(today), "kind": "permission"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today), "date_to": str(today + timedelta(days=1)), "kind": "permission", "hours": 2}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        # hours rejected on full-day kinds
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today + timedelta(days=20)), "date_to": str(today + timedelta(days=20)), "kind": "vacation", "hours": 2}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)
        # a valid permission: recorded with hours
        r = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(today), "date_to": str(today), "kind": "permission", "hours": 2.5, "note": "دكتور"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["hours"], 2.5)
        # a permission day still counts in the report as permission hours, not as a leave day and not as absence
        month = today.strftime("%Y-%m")
        rep = self.c.get(f"/api/attendance/report?month={month}", headers=self.h["admin"])
        row = next(e for e in rep.json()["employees"] if e["user_id"] == uid)
        self.assertEqual(row["permission_count"], 1)
        self.assertEqual(row["permission_hours"], 2.5)
        self.assertEqual(row["leave_count"], 0)
        self.assertNotIn({"date": str(today), "kind": "permission"}, row["leave_days"])
        db = SessionLocal()
        try:
            db.query(Leave).filter(Leave.user_id == uid).delete()
            db.commit()
        finally:
            db.close()

    def test_leave_day_is_not_absent(self):
        today = clock.today()
        y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        uid = self._uid("cashier")
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.shift_schedule = "Morning (09:00 - 17:00)"
            u.weekly_off = "Friday"
            u.created_at = datetime(y - 1, 1, 1)
            db.query(Attendance).filter(Attendance.user_id == uid).delete()
            db.query(Leave).filter(Leave.user_id == uid).delete()
            # a workday whose next day is also a workday (neither is the Friday off)
            d = date(y, m, 1)
            while d.weekday() == 4 or (d + timedelta(days=1)).weekday() == 4:
                d += timedelta(days=1)
            # works d, approved leave d+1 (a workday), nothing else
            db.add(Attendance(user_id=uid, branch_id=u.branch_id, work_date=d, check_in=datetime.combine(d, time(9, 0)),
                              check_out=datetime.combine(d, time(17, 0))))
            lv = Leave(user_id=uid, branch_id=u.branch_id, date_from=d + timedelta(days=1), date_to=d + timedelta(days=1), kind="sick")
            db.add(lv)
            db.commit()
            leave_date = (d + timedelta(days=1)).isoformat()
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={y:04d}-{m:02d}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        row = next(e for e in r.json()["employees"] if e["user_id"] == uid)
        self.assertEqual(row["leave_count"], 1)
        self.assertEqual(row["leave_days"], [{"date": leave_date, "kind": "sick"}])
        self.assertNotIn(leave_date, row["absent_days"])


if __name__ == "__main__":
    unittest.main()
