"""Locking a payroll month freezes each employee's figures: later salary edits do not move them, `live=true`
shows the recomputed numbers, and locking again after an unlock writes a new version."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_psnap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'psnap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, PayrollSnapshot, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class PayrollSnapshotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _row(self, uid, live=False):
        r = self.c.get(f"/api/attendance/report?month={self.month}" + ("&live=true" if live else ""), headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), next(e for e in r.json()["employees"] if e["user_id"] == uid)

    def test_lock_freezes_pay_and_relock_makes_a_new_version(self):
        d = (clock.today().replace(day=1) - timedelta(days=1)).replace(day=10)
        self.month = d.strftime("%Y-%m")
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary = 4160.0
            u.shift_schedule = "09:00-17:00"
            start = datetime.combine(d, datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start, check_out=start + timedelta(hours=10),
                              shift_name="x", status="present", source="manual"))
            db.commit()
            uid = u.id
        finally:
            db.close()
        rep, row = self._row(uid)
        self.assertFalse(rep["locked"])
        self.assertEqual(row["hours"], 10.0)
        before = row["total_pay"]
        self.assertEqual(before, 200.0)

        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": self.month}, headers=self.h["admin"]).status_code, 200)
        # the owner raises the salary after the lock
        self.assertEqual(self.c.put(f"/api/users/{uid}", json={"salary": 8320.0}, headers=self.h["admin"]).status_code, 200)

        rep, row = self._row(uid)
        self.assertTrue(rep["locked"])
        self.assertEqual(row["total_pay"], before)
        rep, live = self._row(uid, live=True)
        self.assertEqual(live["total_pay"], 400.0)

        slip = self.c.get(f"/api/payroll/payslips?month={self.month}&fmt=xlsx", headers=self.h["admin"])
        self.assertEqual(slip.status_code, 200)

        self.assertEqual(self.c.post("/api/payroll/unlock", json={"month": self.month, "note": "fix"}, headers=self.h["admin"]).status_code, 200)
        rep, row = self._row(uid)
        self.assertFalse(rep["locked"])
        self.assertEqual(row["total_pay"], 400.0)
        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": self.month}, headers=self.h["admin"]).status_code, 200)
        db = SessionLocal()
        try:
            versions = sorted({s.version for s in db.query(PayrollSnapshot).filter(PayrollSnapshot.month == self.month)})
        finally:
            db.close()
        self.assertEqual(versions, [1, 2])
        _, row = self._row(uid)
        self.assertEqual(row["total_pay"], 400.0)


if __name__ == "__main__":
    unittest.main()
