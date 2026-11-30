"""A deactivated employee is still on the payroll of the month he worked, and is not absent after he left."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_leaver_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'leaver.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class LeaverPayrollTests(unittest.TestCase):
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

    def test_inactive_employee_with_hours_stays_in_the_month_report(self):
        today = clock.today()
        d = today if today.day > 1 else today
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary = 4160.0
            u.shift_schedule = "09:00-17:00"
            start = datetime.combine(d, datetime.min.time())
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start.replace(hour=0, minute=5),
                              check_out=start.replace(hour=0, minute=5) + timedelta(hours=1), shift_name="x", status="present", source="manual"))
            u.is_active = False
            u.termination_date = d
            db.commit()
            uid = u.id
        finally:
            db.close()
        r = self.c.get(f"/api/attendance/report?month={d.strftime('%Y-%m')}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        row = next((e for e in r.json()["employees"] if e["user_id"] == uid), None)
        self.assertIsNotNone(row, "a leaver with hours must be in the report")
        self.assertFalse(row["is_active"])
        self.assertEqual(row["hours"], 1.0)
        self.assertEqual(row["hourly_rate"], 20.0)
        self.assertEqual(row["total_pay"], 20.0)
        self.assertEqual(row["absent_count"], 0)


if __name__ == "__main__":
    unittest.main()
