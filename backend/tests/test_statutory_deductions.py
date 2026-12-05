"""Payroll statutory deductions (issue 241): owner-set insurance and income-tax rates. Everything defaults
to 0/empty so payroll is unchanged until the owner enters rates. Settings validation, deduction math,
report/net integration, payroll run and payslip lines. Isolated temporary SQLite database."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'st.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.hr import payroll_run  # noqa: E402
from app.modules.hr.payslip import build_payslips_xlsx, net_pay  # noqa: E402
from app.modules.hr.statutory import progressive_tax, statutory_deductions, statutory_settings  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import D  # noqa: E402
from support import login_headers  # noqa: E402

RATES = {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": "12",
         "payroll_tax_brackets": '[{"up_to":1000,"pct":0},{"up_to":null,"pct":10}]'}


class StatutoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.cashier = db.query(User).filter(User.username == "cashier").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        r = self.c.put("/api/settings", json={"settings": {"payroll_insurance_employee_pct": "0", "payroll_insurance_employer_pct": "0",
                                                           "payroll_insurance_floor": "0", "payroll_insurance_ceiling": "0",
                                                           "payroll_tax_exempt_monthly": "0", "payroll_tax_brackets": "[]"}}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)

    def test_settings_validation(self):
        r = self.c.put("/api/settings", json={"settings": RATES}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        bad = ['not json', '[{"up_to":500,"pct":5},{"up_to":400,"pct":10},{"up_to":null,"pct":0}]',
               '[{"up_to":1000,"pct":10}]', '[{"up_to":1000,"pct":120},{"up_to":null,"pct":0}]', '[{"up_to":null,"pct":0},{"up_to":null,"pct":5}]']
        for b in bad:
            r = self.c.put("/api/settings", json={"settings": {"payroll_tax_brackets": b}}, headers=self.h["admin"])
            self.assertEqual(r.status_code, 422, b)
            self.assertEqual(r.json()["code"], "settings_invalid")
        r = self.c.put("/api/settings", json={"settings": {"payroll_insurance_employee_pct": "101"}}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)

    def test_math(self):
        db = SessionLocal()
        try:
            s = statutory_settings(db)  # all defaults: nothing is deducted
            d = statutory_deductions(s, D("3000"))
            self.assertEqual((d["insurance_employee"], d["insurance_employer"], d["income_tax"]), (D("0"), D("0"), D("0")))
        finally:
            db.close()
        s = {"ins_employee_pct": D("11"), "ins_employer_pct": D("12"), "ins_floor": D("0"), "ins_ceiling": D("0"),
             "tax_exempt": D("0"), "tax_brackets": [(D("1000"), D("0")), (None, D("10"))]}
        d = statutory_deductions(s, D("2000"))
        self.assertEqual(d["insurance_employee"], D("220.00"))
        self.assertEqual(d["insurance_employer"], D("240.00"))  # reported, not deducted
        self.assertEqual(d["taxable_income"], D("1780.00"))
        self.assertEqual(d["income_tax"], D("78.00"))  # first 1000 at 0%, 780 at 10%
        banded = statutory_deductions({**s, "ins_floor": D("2000"), "ins_ceiling": D("3000")}, D("5000"))
        self.assertEqual(banded["insurance_base"], D("3000"))  # ceiling caps the base
        self.assertEqual(banded["insurance_employee"], D("330.00"))
        low = statutory_deductions({**s, "ins_floor": D("1000")}, D("500"))
        self.assertEqual(low["insurance_base"], D("1000"))  # floor lifts the base
        zero = statutory_deductions(s, D("0"))
        self.assertEqual(zero["insurance_base"], D("0"))  # no pay: the floor creates no insurance
        self.assertEqual(progressive_tax(D("1500"), [(D("1000"), D("5")), (None, D("10"))]), D("100.00"))

    def test_report_lines_and_net(self):
        self.c.put("/api/settings", json={"settings": RATES}, headers=self.h["admin"])
        self.c.put("/api/payroll/bonus", json={"user_id": self.cashier, "month": "2025-08", "amount": 2000}, headers=self.h["admin"])
        r = self.c.get("/api/attendance/report?month=2025-08", headers=self.h["admin"])
        row = next(e for e in r.json()["employees"] if e["user_id"] == self.cashier)
        gross = row["total_pay"] + row["bonus_amount"]
        ins = round(gross * 0.11, 2)
        tax = round(max(0.0, gross - ins - 1000) * 0.10, 2) if gross - ins > 1000 else 0.0
        self.assertEqual(row["insurance_employee"], ins)
        self.assertEqual(row["insurance_employer"], round(gross * 0.12, 2))
        self.assertEqual(row["income_tax"], tax)
        self.assertEqual(row["net_pay"], round(gross - row["advance_deduction"] - ins - tax, 2))

    def test_run_pays_net_of_statutory_and_old_snapshots_are_unchanged(self):
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            snap = [{"user_id": admin.id, "name_en": "A", "name_ar": "أ", "total_pay": 3000, "bonus_amount": 0,
                     "advance_deduction": 0, "insurance_employee": 330, "income_tax": 167, "branch_id": admin.branch_id}]
            with mock.patch.object(payroll_run, "locked_snapshot", return_value=snap):
                out = payroll_run.run_payroll(db, admin, "2026-02", "cash", admin.branch_id)
            self.assertEqual(out["total_paid_now"], 2503.0)  # 3000 - 330 - 167
            # a snapshot frozen before statutory fields existed pays exactly like before
            snap2 = [{"user_id": admin.id, "name_en": "A", "name_ar": "أ", "total_pay": 1000, "bonus_amount": 0,
                      "advance_deduction": 200, "branch_id": admin.branch_id}]
            with mock.patch.object(payroll_run, "locked_snapshot", return_value=snap2):
                out2 = payroll_run.run_payroll(db, admin, "2026-03", "cash", admin.branch_id)
            self.assertEqual(out2["total_paid_now"], 800.0)
        finally:
            db.close()

    def test_payslip_net_and_xlsx_columns(self):
        e = {"name_en": "A", "name_ar": "أ", "role": "cashier", "days_worked": 26, "hours": 208.0, "salary": 3000.0,
             "hourly_rate": 14.42, "regular_pay": 3000.0, "overtime_pay": 0.0, "total_pay": 3000.0, "bonus_amount": 500.0,
             "advance_deduction": 200.0, "insurance_employee": 385.0, "income_tax": 41.5,
             "late_count": 0, "late_minutes": 0, "early_leave_count": 0, "early_leave_minutes": 0, "absent_count": 0}
        self.assertEqual(net_pay(e), 2873.5)  # 3500 - 200 - 385 - 41.5
        old = {"total_pay": 100.0, "advance_deduction": 40.0}  # row from before statutory fields
        self.assertEqual(net_pay(old), 60.0)
        data = build_payslips_xlsx([e], "2026-01", lang="en")
        rows = list(load_workbook(io.BytesIO(data)).active.iter_rows(values_only=True))
        head = rows[0]
        self.assertEqual(head[11:15], ("Advance deduction", "Insurance", "Income tax", "Net pay"))
        self.assertEqual(rows[1][11:15], (200.0, 385.0, 41.5, 2873.5))
        self.assertEqual(rows[-1][14], 2873.5)  # total row net

    def test_insured_salary_math(self):
        s = {"ins_employee_pct": D("11"), "ins_employer_pct": D("12"), "ins_floor": D("0"), "ins_ceiling": D("0"),
             "tax_exempt": D("0"), "tax_brackets": [(None, D("10"))]}
        d = statutory_deductions(s, D("9000"), D("3000"))  # insured on 3000, taxed on the real 9000
        self.assertEqual(d["insurance_base"], D("3000"))
        self.assertEqual(d["insurance_employee"], D("330.00"))
        self.assertEqual(d["insurance_employer"], D("360.00"))
        self.assertEqual(d["taxable_income"], D("8670.00"))  # 9000 - 330
        banded = statutory_deductions({**s, "ins_ceiling": D("2000")}, D("9000"), D("3000"))
        self.assertEqual(banded["insurance_base"], D("2000"))  # the band still applies to the insured salary
        out = statutory_deductions(s, D("9000"), D("0"))  # explicit 0: no insurance, tax on the full gross
        self.assertEqual((out["insurance_base"], out["insurance_employee"]), (D("0"), D("0")))
        self.assertEqual(out["taxable_income"], D("9000"))
        gross = statutory_deductions(s, D("9000"))  # unset: the real gross, exactly like phase 1
        self.assertEqual(gross["insurance_base"], D("9000"))

    def test_insured_salary_api_is_owner_only_and_feeds_the_report(self):
        self.c.put("/api/settings", json={"settings": RATES}, headers=self.h["admin"])
        # a shift manager cannot set it, on create or on update
        r = self.c.put(f"/api/users/{self.cashier}", json={"insured_salary": 3000}, headers=self.h["shift"])
        self.assertEqual(r.status_code, 403, r.text)
        r = self.c.post("/api/users", json={"username": "tempins", "password": "tempins123", "full_name_en": "T", "full_name_ar": "ت",
                                            "insured_salary": 3000}, headers=self.h["shift"])
        self.assertEqual(r.status_code, 403, r.text)
        # the owner sets it; it shows in the staff list for the owner only
        r = self.c.put(f"/api/users/{self.cashier}", json={"insured_salary": 3000}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.addCleanup(lambda: self.c.put(f"/api/users/{self.cashier}", json={"insured_salary": None}, headers=self.h["admin"]))
        rows = self.c.get("/api/users", headers=self.h["admin"]).json()
        self.assertEqual(next(x for x in rows if x["id"] == self.cashier)["insured_salary"], 3000.0)
        r = self.c.get("/api/attendance/report?month=2025-08", headers=self.h["admin"])
        row = next(e for e in r.json()["employees"] if e["user_id"] == self.cashier)
        self.assertEqual(row["insurance_employee"], 330.0)  # 11% of the insured 3000, not of the real gross
        self.assertEqual(row["insurance_employer"], 360.0)
        gross = row["total_pay"] + row["bonus_amount"]
        tax = round(max(0.0, gross - 330.0 - 1000) * 0.10, 2)  # real gross - employee insurance - 1000 at 0%
        self.assertEqual(row["income_tax"], tax)  # income tax still on the real gross, not the insured salary
        # clearing it (explicit null) falls back to the real gross
        r = self.c.put(f"/api/users/{self.cashier}", json={"insured_salary": None}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get("/api/attendance/report?month=2025-08", headers=self.h["admin"])
        row = next(e for e in r.json()["employees"] if e["user_id"] == self.cashier)
        self.assertEqual(row["insurance_employee"], round(gross * 0.11, 2))

    def test_run_status_surfaces_the_employer_share_without_booking_an_expense(self):
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            snap = [{"user_id": admin.id, "name_en": "A", "name_ar": "أ", "total_pay": 3000, "bonus_amount": 0,
                     "advance_deduction": 0, "insurance_employee": 330, "insurance_employer": 360, "income_tax": 167,
                     "branch_id": admin.branch_id}]
            with mock.patch.object(payroll_run, "locked_snapshot", return_value=snap):
                out = payroll_run.run_status(db, "2026-02")
            self.assertEqual(out["insurance_employer_total"], 360.0)
            snap2 = [{"user_id": admin.id, "name_en": "A", "name_ar": "أ", "total_pay": 1000, "bonus_amount": 0,
                      "advance_deduction": 0, "branch_id": admin.branch_id}]  # frozen before statutory fields
            with mock.patch.object(payroll_run, "locked_snapshot", return_value=snap2):
                out2 = payroll_run.run_status(db, "2026-02")
            self.assertEqual(out2["insurance_employer_total"], 0.0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
