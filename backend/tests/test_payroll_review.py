"""Line-by-line review of payroll inputs: settings that drive pay must be validated, and absurd months must not crash the report."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payrev_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payrev.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary = 4160.0
            u.shift_schedule = "Morning (09:00 - 17:00)"
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def put(self, **kv):
        return self.c.put("/api/settings", json={"settings": kv}, headers=self.h)

    def test_01_pay_settings_are_validated(self):
        for key, bad in (("payroll_hours_divisor", "nan"), ("payroll_hours_divisor", "-5"), ("payroll_hours_divisor", "0"),
                         ("payroll_hours_divisor", "inf"), ("payroll_hours_divisor", "abc"),
                         ("overtime_multiplier_day", "-2"), ("overtime_multiplier_night", "nan"), ("overtime_multiplier_day", "99")):
            self.assertEqual(self.put(**{key: bad}).status_code, 422, (key, bad))
        self.assertEqual(self.put(payroll_hours_divisor="208", overtime_multiplier_day="1.35", overtime_multiplier_night="1.7").status_code, 200)

    def test_02_report_survives_bad_stored_pay_settings(self):
        db = SessionLocal()
        try:
            for k, v in (("payroll_hours_divisor", "nan"), ("overtime_multiplier_day", "-3"), ("overtime_multiplier_night", "inf")):
                db.merge(SystemSetting(key=k, value=v))
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/attendance/report?month=2026-10", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        for e in r.json()["employees"]:
            self.assertGreaterEqual(e["hourly_rate"], 0)
            self.assertGreaterEqual(e["overtime_multiplier"], 1)
            self.assertEqual(e["total_pay"], e["total_pay"])  # not NaN
        self.assertEqual(r.json()["employees"][0]["hourly_rate"] * 208 - r.json()["employees"][0]["salary"] < 1, True)

    def test_03_absurd_months_are_a_400_not_a_crash(self):
        for m in ("0000-05", "9999-12", "1000-01"):
            r = self.c.get(f"/api/attendance/report?month={m}", headers=self.h)
            self.assertEqual(r.status_code, 400, (m, r.status_code))
        self.assertEqual(self.c.get("/api/attendance/report?month=2026-13", headers=self.h).status_code, 400)


if __name__ == "__main__":
    unittest.main()
