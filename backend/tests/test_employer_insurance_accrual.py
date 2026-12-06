"""The employer's own insurance share is accrued when the month is run, not when the state is paid (owner decision on
#1317). Hand-computed for the same pay as the payroll books: gross 4980.00, employee insurance 547.80, tax 343.22,
advance 300.00, net 3788.98, and the employer's 12% share 597.60. The total expense is
net + insurance + tax + advance + employer share = 5577.60, and the sheet balances. An employee with no percentage
anywhere accrues nothing and is listed on the month instead of guessing a rate. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_employer_ins_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ei.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Expense, PayrollPayment, User  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.finance.finance_service import finance_summary  # noqa: E402
from app.modules.hr.statutory import statutory_deductions  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

MONTH = "2026-03"
NET = Decimal("4088.98")              # 4980.00 gross - 547.80 insurance - 343.22 tax (no advance in this test)
INSURANCE = Decimal("547.80")
TAX = Decimal("343.22")
GROSS = Decimal("4980.00")
EMPLOYER = Decimal("597.60")          # 4980.00 x 12%
TOTAL_ONE = Decimal("5577.60")        # net + insurance + tax + the employer share of that one pay
TOTAL_BOTH = Decimal("10557.60")      # both pays' net + insurance + tax, plus the one employer share
RATES = {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": "0",
         "payroll_insurance_floor": "0", "payroll_insurance_ceiling": "0", "payroll_tax_exempt_monthly": "0",
         "payroll_tax_brackets": '[{"up_to":1000,"pct":0},{"up_to":null,"pct":10}]'}


def scheduled(start=date(2026, 3, 1), end=date(2026, 3, 31)):
    d, out = start, []
    while d <= end:
        if d.weekday() != 4:
            out.append(d)
        d += timedelta(days=1)
    return out


def rows_of(tb: dict) -> dict:
    return {r["code"]: r for r in tb["accounts"]}


class EmployerShare(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.query(Expense).filter(Expense.expense_date >= date(2026, 3, 1), Expense.expense_date <= date(2026, 3, 31)).delete()
            cls.ids = {}
            for key, username in (("with_pct", "cashier"), ("no_pct", "pharmacist")):
                u = db.query(User).filter(User.username == username).first()
                u.salary, u.shift_schedule, u.weekly_off = 4160.0, "09:00-17:00", "friday"
                u.created_at = datetime(2026, 3, 1)
                u.allowance = 500.0
                u.overtime_limit_hours, u.overtime_multiplier = 200.0, 1.5
                u.insurance_employer_pct = 12 if key == "with_pct" else None  # the other one has no percentage at all
                for d in scheduled():
                    start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                    db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start,
                                      check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
                cls.ids[key] = u.id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
            # A month with no attendance rows now pays that month's salary (#1582): the other seeded staff would each
            # add a pay and its employer share, and this test's figures are for its two employees only.
            db.query(User).filter(User.id.notin_(list(cls.ids.values()))).update(
                {User.salary: 0.0, User.allowance: 0.0}, synchronize_session=False)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        assert cls.c.put("/api/settings", json={"settings": RATES}, headers=cls.h).status_code == 200
        assert cls.c.post("/api/payroll/lock", headers=cls.h, json={"month": MONTH, "note": ""}).status_code == 200
        r = cls.c.post("/api/payroll/run", headers=cls.h, json={"month": MONTH, "payment_method": "bank_transfer"})
        assert r.status_code == 200, r.text
        cls.run_result = r.json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def payments(self):
        db = SessionLocal()
        try:
            return {p.user_id: p for p in db.query(PayrollPayment).filter(PayrollPayment.month == MONTH).all()}
        finally:
            db.close()

    def test_a_the_employee_with_a_percentage_accrues_the_employer_share(self):
        # 4980.00 x 12% = 597.60, on the same base the employee's own 11% came from
        self.assertEqual(self.payments()[self.ids["with_pct"]].employer_insurance, float(EMPLOYER))
        db = SessionLocal()
        try:
            entries = [e for e in ledger.journal(db, date(2026, 3, 1), date(2026, 3, 31)) if e["source"] == "employer_insurance"]
        finally:
            db.close()
        self.assertEqual(len(entries), 1)  # one accrual: the other employee has no percentage
        self.assertEqual({c: (d, cr) for c, d, cr in entries[0]["lines"]},
                         {"6150": (EMPLOYER, Decimal("0")), "2220": (Decimal("0"), EMPLOYER)})

    def test_b_the_employee_without_a_percentage_accrues_nothing_and_is_listed(self):
        self.assertEqual(self.payments()[self.ids["no_pct"]].employer_insurance, 0.0)
        self.assertEqual(self.run_result["insurance_employer_missing_count"], 1)
        self.assertEqual([m["user_id"] for m in self.run_result["insurance_employer_missing"]], [self.ids["no_pct"]])
        # and the month is not short of the amount he would have accrued: it is simply not there
        self.assertEqual(self.run_result["insurance_employer_total"], float(EMPLOYER))

    def test_c_the_total_expense_is_net_plus_insurance_plus_tax_plus_advance_plus_the_employer_share(self):
        db = SessionLocal()
        try:
            tb = ledger.trial_balance(ledger.journal(db, date(2026, 3, 1), date(2026, 3, 31)))
            bs = ledger.balance_sheet(db, date(2026, 3, 31))
            admin = db.get(User, self.admin_id)
            pl = profit_loss(db, MONTH, None, admin)
            summary = finance_summary(db, admin, None, 0, date(2026, 3, 1), date(2026, 3, 31))
        finally:
            db.close()
        r = rows_of(tb)
        self.assertEqual(r["6100"]["debit"], float(GROSS * 2))      # both pays at their gross
        self.assertEqual(r["6150"]["debit"], float(EMPLOYER))       # one employer share: the other has no percentage
        self.assertEqual(Decimal(str(round(r["6100"]["debit"] + r["6150"]["debit"], 2))), TOTAL_BOTH)
        # per pay: net + insurance + tax + the employer share; summed over the two pays
        self.assertEqual(TOTAL_ONE, NET + INSURANCE + TAX + EMPLOYER)
        self.assertEqual(TOTAL_BOTH, NET * 2 + INSURANCE * 2 + TAX * 2 + EMPLOYER)
        self.assertTrue(tb["balanced"])
        self.assertTrue(bs["balanced"])
        self.assertEqual({row["code"]: row["amount"] for row in bs["liabilities"]}["2220"], float(EMPLOYER))
        # the profit and loss and the finance page read the same total the ledger shows for the month
        self.assertEqual(Decimal(str(pl["total_expenses"])), TOTAL_BOTH)
        self.assertEqual(Decimal(str({row["category"]: row["amount"] for row in pl["expenses"]}["employer_insurance"])), EMPLOYER)
        self.assertEqual(Decimal(str(summary["pnl"]["operating_expenses"])), TOTAL_BOTH)

    def test_d_the_setting_is_the_default_and_a_percentage_of_zero_accrues_nothing(self):
        s = {"ins_employee_pct": Decimal("11"), "ins_employer_pct": Decimal("12"), "ins_floor": Decimal("0"),
             "ins_ceiling": Decimal("0"), "tax_exempt": Decimal("0"), "tax_brackets": []}
        self.assertEqual(statutory_deductions(s, GROSS)["insurance_employer"], EMPLOYER)          # the shop default
        self.assertEqual(statutory_deductions(s, GROSS, None, 0)["insurance_employer"], Decimal("0"))  # his own 0


class LegacyPaymentAccruesNothing(unittest.TestCase):
    """A payment made before migration 0077 carries NULL there: it accrues nothing, so a recorded month keeps its figure."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Expense).filter(Expense.expense_date >= date(2026, 2, 1), Expense.expense_date <= date(2026, 2, 28)).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            exp = Expense(branch_id=u.branch_id, category="salaries", description="Payroll 2026-02 - legacy",
                          amount=float(NET), payment_method="bank_transfer", expense_date=date(2026, 2, 28))
            db.add(exp)
            db.flush()
            db.add(PayrollPayment(month="2026-02", user_id=u.id, amount=float(NET), payment_method="bank_transfer",
                                  expense_id=exp.id, paid_at=datetime(2026, 2, 28, 12), gross_amount=float(GROSS),
                                  insurance_withheld=float(INSURANCE), tax_withheld=float(TAX), advance_booked=0.0))
            db.commit()
            cls.feb = ledger.trial_balance(ledger.journal(db, date(2026, 2, 1), date(2026, 2, 28)))
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_legacy_payment_books_no_employer_share(self):
        r = rows_of(self.feb)
        self.assertNotIn("6150", r)
        self.assertNotIn("2220", r)
        self.assertEqual(r["6100"]["debit"], float(GROSS))  # the gross entry of part 2 still applies


if __name__ == "__main__":
    unittest.main()
