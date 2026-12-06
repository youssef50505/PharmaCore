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

    def test_a_whole_month_with_no_attendance_pays_every_salary_and_accrues_every_insurance(self):
        """Seven employees, a month with nothing recorded, hand-computed: the salaries expense is the sum of the
        seven salaries and the statutory lines are 11% and 10% of them, to the piaster."""
        month = "2026-09"  # a past month the demo has no attendance in, untouched by the other tests here
        rates = {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": "10",
                 "payroll_insurance_floor": "0", "payroll_insurance_ceiling": "0",
                 "payroll_tax_exempt_monthly": "450",
                 "payroll_tax_brackets": '[{"up_to":1000,"pct":0},{"up_to":null,"pct":10}]'}
        self.assertEqual(self.c.put("/api/settings", json={"settings": rates}, headers=self.h).status_code, 200)
        from app.models import Expense, User
        with SessionLocal() as db:
            # the arithmetic below is on the salary itself: no per-employee insured salary or own employer percentage
            db.query(User).update({User.insured_salary: None, User.insurance_employer_pct: None}, synchronize_session=False)
            # this test owns the payroll it adds up by hand: the demo staff carry the shop's own salaries, which are
            # not the seven figures the arithmetic below is written for
            staff = db.query(User).filter(User.is_active == True).order_by(User.id).all()  # noqa: E712
            for user, salary in zip(staff, (18000.0, 12500.0, 7500.0, 10500.0, 15000.0, 7500.0, 5000.0)):
                user.salary = salary
            db.commit()
            salaries = {u.id: float(u.salary or 0) for u in db.query(User).filter(User.is_active == True).all()}  # noqa: E712
        self.assertEqual(len(salaries), 7, salaries)
        total = round(sum(salaries.values()), 2)
        self.assertEqual(total, 76000.00)  # 18000 + 12500 + 7500 + 10500 + 15000 + 7500 + 5000

        self.assertEqual(self.c.post("/api/payroll/lock", json={"month": month}, headers=self.h).status_code, 200)
        r = self.c.post("/api/payroll/run", json={"month": month, "payment_method": "bank_transfer"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        # what the run reports as paid is the net it hands over, which is the gross less each person's own
        # deductions; the gross is what the expense rows carry, checked below
        self.assertEqual(Decimal(str(r.json()["total_paid"])),
                         sum((Decimal(str(e["net_pay"])) for e in r.json()["employees"]), Decimal("0.00")))

        # seven pay rows, one per employee, and nothing else in the month
        with SessionLocal() as db:
            from datetime import date
            rows = db.query(Expense).filter(Expense.expense_date >= date(2026, 9, 1),
                                            Expense.expense_date <= date(2026, 9, 30)).all()
            self.assertEqual([e.category for e in rows], ["salaries"] * 7)
            self.assertEqual(round(sum(float(e.amount) for e in rows), 2),
                             round(float(r.json()["total_paid"]), 2))

        # every one of the seven carries the insurance on his own salary, at the shop's rate
        report = self.c.get(f"/api/attendance/report?month={month}", headers=self.h).json()["employees"]
        self.assertEqual(len(report), 7)
        for e in report:
            self.assertEqual(Decimal(str(e["insurance_employee"])),
                             (Decimal(str(salaries[e["user_id"]])) * Decimal("11") / 100).quantize(Decimal("0.01")),
                             f"{e['name_en']} insurance")
        tb = self.c.get("/api/ledger/trial-balance", headers=self.h,
                        params={"date_from": f"{month}-01", "date_to": f"{month}-30"}).json()
        accounts = {x["code"]: x for x in tb["accounts"]}
        self.assertEqual(Decimal(str(accounts["6100"]["balance"])), Decimal("76000.00"))   # the seven salaries
        self.assertEqual(Decimal(str(accounts["2200"]["balance"])), Decimal("-8360.00"))   # 76000 x 11%
        self.assertEqual(Decimal(str(accounts["2220"]["balance"])), Decimal("-7600.00"))   # 76000 x 10%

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
