"""Payroll-ready attendance export through /api/reports/export?report_type=attendance."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attx_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'attx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Leave, User  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import clock


class AttendanceExportTests(unittest.TestCase):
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

    def test_xlsx_and_pdf_export(self):
        today = clock.today()
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=today,
                              check_in=datetime.combine(today, time(9, 0)), check_out=datetime.combine(today, time(17, 30))))
            db.commit()
        finally:
            db.close()
        month = today.strftime("%Y-%m")
        r = self.c.get(f"/api/reports/export?report_type=attendance&fmt=xlsx&month={month}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertGreater(len(r.content), 1000)
        r = self.c.get(f"/api/reports/export?report_type=attendance&fmt=pdf&month={month}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_access_rules(self):
        # shift manager can export (view_staff), cashier cannot
        r = self.c.get("/api/reports/export?report_type=attendance&fmt=xlsx", headers=self.h["shift"])
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get("/api/reports/export?report_type=attendance&fmt=xlsx", headers=self.h["cashier"])
        self.assertEqual(r.status_code, 403)
        # cashier still cannot export the other reports either
        r = self.c.get("/api/reports/export?report_type=sales&fmt=xlsx", headers=self.h["cashier"])
        self.assertEqual(r.status_code, 403)
        # bad month rejected
        r = self.c.get("/api/reports/export?report_type=attendance&fmt=pdf&month=2026-13", headers=self.h["admin"])
        self.assertEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
