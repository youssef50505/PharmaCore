"""Payslip PDF and net_pay: owner only, one page per employee, numbers from the report."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_slip_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'slip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, PayrollBonus, User  # noqa: E402
from app.modules.hr.payslip import net_pay  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class PayslipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            cls.uid = u.id
            u.salary = 2080.0  # hourly 10.00 at the 208 divisor
            for day in (2, 3):
                db.add(Attendance(user_id=u.id, branch_id=u.branch_id or 1, work_date=date(2026, 3, day),
                                  check_in=datetime(2026, 3, day, 9, 0), check_out=datetime(2026, 3, day, 17, 0)))
            db.add(PayrollBonus(user_id=u.id, month="2026-03", amount=50.0, note="جهد"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_net_pay_is_pay_plus_bonus_minus_deduction(self):
        self.assertEqual(net_pay({"total_pay": 160.0, "bonus_amount": 50.0, "advance_deduction": 30.0}), 180.0)
        rep = self.c.get("/api/attendance/report?month=2026-03", headers=self.h["admin"]).json()["employees"]
        row = [e for e in rep if e["user_id"] == self.uid][0]
        self.assertEqual(row["total_pay"], 160.0)
        self.assertEqual(row["net_pay"], 210.0)
        shift_rep = self.c.get("/api/attendance/report?month=2026-03", headers=self.h["shift"]).json()["employees"]
        self.assertTrue(all("net_pay" not in e for e in shift_rep))

    def test_owner_only(self):
        for who in ("cashier", "shift"):
            self.assertEqual(self.c.get("/api/payroll/payslips?month=2026-03", headers=self.h[who]).status_code, 403)
        self.assertEqual(self.c.get("/api/payroll/payslips?month=2026-03").status_code, 401)

    def test_one_page_per_employee_and_single_employee(self):
        allp = self.c.get("/api/payroll/payslips?month=2026-03", headers=self.h["admin"])
        self.assertEqual(allp.status_code, 200, allp.text)
        self.assertEqual(allp.headers["content-type"], "application/pdf")
        self.assertTrue(allp.content.startswith(b"%PDF"))
        users = self.c.get("/api/attendance/report?month=2026-03", headers=self.h["admin"]).json()["employees"]
        import re
        pages = lambda b: len(re.findall(rb"/Type\s*/Page[^s]", b))  # noqa: E731
        one = self.c.get(f"/api/payroll/payslips?month=2026-03&user_id={self.uid}&lang=en", headers=self.h["admin"])
        self.assertEqual(one.status_code, 200)
        self.assertEqual(pages(one.content), 1)
        self.assertEqual(pages(allp.content), len(users))
        self.assertEqual(self.c.get("/api/payroll/payslips?month=2026-03&user_id=99999", headers=self.h["admin"]).status_code, 404)
        self.assertEqual(self.c.get("/api/payroll/payslips?month=2026-13", headers=self.h["admin"]).status_code, 400)

    def test_excel_sheet_has_numbers_and_total_and_is_owner_only(self):
        import io
        from openpyxl import load_workbook
        r = self.c.get("/api/payroll/payslips?month=2026-03&fmt=xlsx", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("spreadsheetml", r.headers["content-type"])
        ws = load_workbook(io.BytesIO(r.content)).active
        rows = list(ws.iter_rows(values_only=True))
        head = rows[0]
        mine = [x for x in rows[1:] if x[0] == "عمر خالد"][0]
        self.assertEqual(mine[head.index("صافي المرتب")], 210.0)
        self.assertEqual(mine[head.index("المكافأة")], 50.0)
        self.assertEqual(rows[-1][0], "الإجمالي")
        self.assertEqual(rows[-1][head.index("صافي المرتب")], round(sum(x[head.index("صافي المرتب")] for x in rows[1:-1]), 2))
        for who in ("cashier", "shift"):
            self.assertEqual(self.c.get("/api/payroll/payslips?month=2026-03&fmt=xlsx", headers=self.h[who]).status_code, 403)
        en = self.c.get("/api/payroll/payslips?month=2026-03&fmt=xlsx&lang=en", headers=self.h["admin"])
        en_head = list(load_workbook(io.BytesIO(en.content)).active.iter_rows(values_only=True))[0]
        self.assertEqual(tuple(en_head[12:15]), ("Insurance", "Income tax", "Net pay"))  # statutory deduction columns sit before Net pay (issue 241)


if __name__ == "__main__":
    unittest.main()
