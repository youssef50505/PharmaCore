"""A month's salary is paid for a month: no attendance rows means nothing was recorded, not that nothing is owed.

A pharmacy pays a salaried employee their month whether or not the till recorded hours for them, and attendance drives
overtime and deductions rather than the base. Before this, a month with no attendance rows paid 0.00 for every
employee, and the payroll screen explained the zeros with advance instalments that did not exist.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_no_att_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payroll.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PayrollNoAttendanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_full_month_with_no_attendance_rows_pays_the_month_salary(self):
        month = "2026-11"  # a month the demo has no attendance in
        r = self.c.get(f"/api/attendance/report?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        emps = r.json()["employees"]
        self.assertTrue(emps)
        for e in emps:
            self.assertTrue(e["full_salary_no_attendance"], e["name_en"])
            self.assertEqual(Decimal(str(e["total_pay"])), Decimal(str(e["salary"])).quantize(Decimal("0.01")),
                             f"{e['name_en']} is paid the month's salary, to the piastre")

    def test_the_run_pays_it_and_blames_no_advance_for_it(self):
        month = "2026-11"
        r = self.c.post("/api/payroll/lock", json={"month": month}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get(f"/api/payroll/run?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        run = r.json()
        for e in run["employees"]:
            self.assertGreater(e["net_pay"], 0, f"{e['name_en']} has a salary and a month with no rows to pay it for")
        # nothing is blamed on advances, because there is no advance in this database
        self.assertEqual(run["no_pay_advance_count"], 0)
        self.assertEqual(run["no_pay_nothing_due_count"], 0)
