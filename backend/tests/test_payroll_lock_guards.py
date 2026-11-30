"""A locked payroll month rejects attendance corrections, leave changes and advance skips with 409."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_plock_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'plock.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Leave, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


def _prev_month_day(day: int) -> date:
    first = clock.today().replace(day=1)
    return (first - timedelta(days=1)).replace(day=day)


class PayrollLockGuardTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_locked_month_is_frozen_and_unlock_releases_it(self):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            uid, bid = u.id, u.branch_id
            d = _prev_month_day(10)
            a = Attendance(user_id=uid, branch_id=bid, work_date=d, check_in=datetime.combine(d, datetime.min.time()).replace(hour=9),
                           check_out=datetime.combine(d, datetime.min.time()).replace(hour=17), shift_name="x", status="present", source="manual")
            db.add(a)
            db.commit()
            att_id = a.id
        finally:
            db.close()
        month = d.strftime("%Y-%m")
        leave = self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(_prev_month_day(20)), "date_to": str(_prev_month_day(20)), "kind": "vacation"}, headers=self.h["admin"])
        self.assertEqual(leave.status_code, 200, leave.text)
        adv = self.c.post("/api/advances", json={"user_id": uid, "amount": 300, "advance_date": str(d), "installments": 3}, headers=self.h["admin"])
        self.assertEqual(adv.status_code, 200, adv.text)

        r = self.c.post("/api/payroll/lock", json={"month": month, "note": "paid"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)

        fix = {"check_in": datetime.combine(d, datetime.min.time()).replace(hour=8).isoformat(), "check_out": datetime.combine(d, datetime.min.time()).replace(hour=18).isoformat()}
        for r in (
            self.c.put(f"/api/attendance/{att_id}", json=fix, headers=self.h["admin"]),
            self.c.post("/api/leaves", json={"user_id": uid, "date_from": str(_prev_month_day(2)), "date_to": str(_prev_month_day(3)), "kind": "sick"}, headers=self.h["admin"]),
            self.c.delete(f"/api/leaves/{leave.json()['id']}", headers=self.h["admin"]),
            self.c.post(f"/api/advances/{adv.json()['id']}/skip", json={"period": month}, headers=self.h["admin"]),
        ):
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("payroll_month_locked", r.text)

        r = self.c.post("/api/payroll/unlock", json={"month": month, "note": "owner fix"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.c.put(f"/api/attendance/{att_id}", json=fix, headers=self.h["admin"]).status_code, 200)
        self.assertEqual(self.c.delete(f"/api/leaves/{leave.json()['id']}", headers=self.h["admin"]).status_code, 200)


if __name__ == "__main__":
    unittest.main()
