"""Attendance at scale: GET /api/attendance, GET /api/attendance/report and the payroll export
(GET /api/reports/export?report_type=attendance). Isolated DB, a full month of rows for many employees.

What is pinned here: the list keeps a flat query count and a correct total however big the page is,
and the report and the xlsx export stay complete and inside a per-employee query budget. Test only,
no application code is changed by this file."""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

EMPLOYEES = 80
DAYS = 28  # a full past month, so no day is "today" and the result does not depend on the clock


class AttendanceScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            template = {c.name: getattr(admin, c.name) for c in User.__table__.columns if c.name != "id"}
            for i in range(EMPLOYEES):
                row = dict(template, username=f"perf_emp{i:03d}", full_name_en=f"Perf Emp {i:03d}", role="pharmacist")
                row = {k: v for k, v in row.items() if v is not None}
                db.add(User(**row))
            db.commit()
            last_month_end = clock.today().replace(day=1) - timedelta(days=1)
            first = last_month_end.replace(day=1)
            cls.month = first.strftime("%Y-%m")
            cls.expected_hours = {}
            rows = []
            for u in db.query(User).filter(User.username.like("perf_emp%")).all():
                total = 0.0
                for k in range(DAYS):
                    day = first + timedelta(days=k)
                    late = k % 20
                    cin = datetime.combine(day, time(9, 0)) + timedelta(minutes=late)
                    cout = datetime.combine(day, time(17, 0))
                    total += (cout - cin).total_seconds() / 3600
                    rows.append(dict(user_id=u.id, branch_id=u.branch_id, work_date=day, check_in=cin, check_out=cout,
                                     shift_name="Morning", status="present", notes="", source="manual"))
                cls.expected_hours[u.id] = round(total, 2)
            db.bulk_insert_mappings(Attendance, rows)
            db.commit()
            cls.total_rows = len(rows)
            cls.admin_rows = db.query(Attendance).count()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _count(self, path):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(path, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        return r, n["v"]

    def test_TC_ATT_PERF_01_list_query_count_is_flat(self):
        r1, c1 = self._count("/api/attendance?limit=2")
        r2, c2 = self._count("/api/attendance?limit=1000")
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual((len(r1.json()), len(r2.json())), (2, 1000))
        self.assertEqual(c1, c2, f"attendance list queries grew with the page: {c1} vs {c2}")

    def test_TC_ATT_PERF_02_list_pages_cover_every_row_once(self):
        seen = []
        offset = 0
        while True:
            r = self.c.get(f"/api/attendance?limit=1000&offset={offset}", headers=self.h)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(int(r.headers["X-Total-Count"]), self.admin_rows)
            page = r.json()
            if not page:
                break
            seen.extend(p["id"] for p in page)
            offset += 1000
        self.assertEqual(len(seen), self.admin_rows)
        self.assertEqual(len(set(seen)), self.admin_rows, "a row was repeated or skipped between pages")
        self.assertGreaterEqual(self.admin_rows, self.total_rows)

    def test_TC_ATT_PERF_03_report_is_complete_and_exact(self):
        r = self.c.get(f"/api/attendance/report?month={self.month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        emps = {e["user_id"]: e for e in r.json()["employees"]}
        for uid, hours in self.expected_hours.items():
            self.assertIn(uid, emps)
            self.assertEqual(emps[uid]["days_worked"], DAYS)
            self.assertAlmostEqual(emps[uid]["hours"], hours, places=1)

    def test_TC_ATT_PERF_04_report_and_export_stay_inside_a_per_employee_query_budget(self):
        # Today the pay block reads two settings per employee (about 2 queries each). Allow 3 so the test
        # catches a worse regression, and tighten it when that read is hoisted out of the loop.
        budget = 3 * (EMPLOYEES + 1) + 60
        r, q_report = self._count(f"/api/attendance/report?month={self.month}")
        self.assertEqual(r.status_code, 200)
        r, q_export = self._count(f"/api/reports/export?report_type=attendance&fmt=xlsx&month={self.month}")
        self.assertEqual(r.status_code, 200)
        self.assertLessEqual(q_report, budget, f"report used {q_report} queries for {EMPLOYEES} employees")
        self.assertLessEqual(q_export, budget, f"export used {q_export} queries for {EMPLOYEES} employees")

    def test_TC_ATT_PERF_05_xlsx_export_lists_every_employee(self):
        r = self.c.get(f"/api/reports/export?report_type=attendance&fmt=xlsx&month={self.month}", headers=self.h)
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        cells = {str(c.value) for row in ws.iter_rows() for c in row if c.value is not None}
        missing = [i for i in range(EMPLOYEES) if f"Perf Emp {i:03d}" not in cells]
        self.assertEqual(missing, [], f"employees missing from the export: {missing[:5]}")


if __name__ == "__main__":
    unittest.main()
