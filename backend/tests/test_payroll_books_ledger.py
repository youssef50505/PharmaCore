"""The books a payroll run posts, hand-computed to the piaster: gross 4980.00, employee insurance 547.80, income tax
343.22, advance installment 300.00, net 3788.98. The whole gross is the salary expense (Dr 6100 4980.00); the net is
the only credit to the money account (Cr 1010 3788.98); the rest is owed or taken off the advance (Cr 2200 547.80,
Cr 2210 343.22, Cr 1300 300.00). The profit and loss reads the same gross. A payment from before migration 0076 carries
nothing withheld and books the net only, so a closed month keeps the figure it had. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_books_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AccountingPeriodClose, Attendance, EmployeeAdvance, Expense, PayrollPayment, User  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.finance.finance_service import finance_summary  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

MONTH = "2026-03"
FEB, MAR = date(2026, 2, 1), date(2026, 3, 1)
NET = Decimal("3788.98")
INSURANCE = Decimal("547.80")
TAX = Decimal("343.22")
ADVANCE = Decimal("300.00")
GROSS = Decimal("4980.00")            # net + insurance + tax + advance
RATES = {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": "12", "payroll_insurance_floor": "0",
         "payroll_insurance_ceiling": "0", "payroll_tax_exempt_monthly": "0",
         "payroll_tax_brackets": '[{"up_to":1000,"pct":0},{"up_to":null,"pct":10}]'}


def scheduled(start=date(2026, 3, 1), end=date(2026, 3, 31)):
    d, out = start, []
    while d <= end:
        if d.weekday() != 4:
            out.append(d)
        d += timedelta(days=1)
    return out


def month_last(day: date) -> date:
    return date(day.year, day.month, 28) if day.month == 2 else day


def lines_of(entry: dict) -> dict:
    return {code: (d, c) for code, d, c in entry["lines"]}


def rows_of(tb: dict) -> dict:
    return {r["code"]: r for r in tb["accounts"]}


class PayrollBooksLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            # the month holds this pay and nothing else, so its expense total is the pay itself
            db.query(Expense).filter(Expense.expense_date >= FEB, Expense.expense_date <= date(2026, 3, 31)).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.shift_schedule, u.weekly_off = 4160.0, "09:00-17:00", "friday"
            # a month's salary is paid even with no attendance rows, so the rest of the demo staff carries no
            # salary in this fixture: otherwise six more pays land in the month under test
            db.query(User).filter(User.id != u.id).update({User.salary: 0.0}, synchronize_session=False)
            u.created_at = datetime(2026, 3, 1)
            u.allowance = 500.0
            u.overtime_limit_hours, u.overtime_multiplier = 200.0, 1.5
            for d in scheduled():
                start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start,
                                  check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
            cls.user_id, cls.branch_id = u.id, u.branch_id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
            # February: a pay from before migration 0076 (nothing withheld recorded), in a closed month
            feb = Expense(branch_id=u.branch_id, category="salaries", description="Payroll 2026-02 - legacy",
                          amount=float(NET), payment_method="bank_transfer", expense_date=date(2026, 2, 28))
            db.add(feb)
            db.flush()
            db.add(PayrollPayment(month="2026-02", user_id=u.id, amount=float(NET), payment_method="bank_transfer",
                                  expense_id=feb.id, paid_by=cls.admin_id, paid_at=datetime(2026, 2, 28, 12)))
            db.add(AccountingPeriodClose(month="2026-02", closed_by=cls.admin_id, note="", summary=json.dumps({})))
            db.commit()
            cls.feb_before = ledger.trial_balance(ledger.journal(db, FEB, month_last(FEB)))
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        assert cls.c.put("/api/settings", json={"settings": RATES}, headers=cls.h).status_code == 200
        r = cls.c.post("/api/advances", headers=cls.h,
                       json={"user_id": cls.user_id, "amount": 600.0, "advance_date": "2026-03-10", "installments": 2})
        assert r.status_code == 200, r.text
        assert cls.c.post("/api/payroll/lock", headers=cls.h, json={"month": MONTH, "note": ""}).status_code == 200
        r = cls.c.post("/api/payroll/run", headers=cls.h, json={"month": MONTH, "payment_method": "bank_transfer"})
        assert r.status_code == 200, r.text
        db = SessionLocal()
        try:
            pay = db.query(PayrollPayment).filter(PayrollPayment.month == MONTH, PayrollPayment.user_id == cls.user_id).one()
            cls.pay_id, cls.expense_id = pay.id, pay.expense_id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def session(self):
        return SessionLocal()

    def march_entry(self, db):
        return next(e for e in ledger.journal(db, MAR, date(2026, 3, 31))
                    if e["source"] == "expenses" and e["memo"] == f"Expense #{self.expense_id} salaries (gross pay)")

    def test_a_the_run_books_the_whole_gross_and_only_the_net_leaves_the_account(self):
        # 200 h x 20.00 + 16 h x 20.00 x 1.5 + 500.00 allowance = 4980.00 gross; insurance 11% = 547.80;
        # tax (4980.00 - 547.80 - 1000.00) x 10% = 343.22; advance installment 300.00; net = 3788.98
        db = self.session()
        try:
            entry = self.march_entry(db)
        finally:
            db.close()
        self.assertEqual(entry["date"], date(2026, 3, 31))
        self.assertEqual(lines_of(entry), {"6100": (GROSS, Decimal("0")),
                                           "1010": (Decimal("0"), NET),
                                           "2200": (Decimal("0"), INSURANCE),
                                           "2210": (Decimal("0"), TAX),
                                           "1300": (Decimal("0"), ADVANCE)})

    def test_b_the_expense_is_net_plus_insurance_plus_tax_plus_advance_and_the_sheet_balances(self):
        db = self.session()
        try:
            entry = lines_of(self.march_entry(db))
            tb = ledger.trial_balance(ledger.journal(db, MAR, date(2026, 3, 31)))
            bs = ledger.balance_sheet(db, date(2026, 3, 31))
        finally:
            db.close()
        debit, credit = entry["6100"][0], sum((entry[k][1] for k in ("1010", "2200", "2210", "1300")), Decimal("0"))
        self.assertEqual(debit, credit)
        self.assertEqual(credit, NET + INSURANCE + TAX + ADVANCE)
        self.assertEqual(rows_of(tb)["6100"]["debit"], float(GROSS))
        self.assertTrue(tb["balanced"])
        self.assertTrue(bs["balanced"])
        assets = {r["code"]: r["amount"] for r in bs["assets"]}
        liabilities = {r["code"]: r["amount"] for r in bs["liabilities"]}
        # the advance itself is posted (600.00 out of the drawer) and the run took its 300.00 installment off it
        self.assertEqual(assets["1300"], 600.00 - float(ADVANCE))
        self.assertEqual(liabilities["2200"], float(INSURANCE))
        self.assertEqual(liabilities["2210"], float(TAX))

    def test_c_the_profit_and_loss_reads_the_same_gross_as_the_ledger(self):
        db = self.session()
        try:
            admin = db.get(User, self.admin_id)
            pl = profit_loss(db, MONTH, None, admin)
            summary = finance_summary(db, admin, None, 0, MAR, date(2026, 3, 31))
            ledger_salaries = Decimal(str(rows_of(ledger.trial_balance(ledger.journal(db, MAR, date(2026, 3, 31))))["6100"]["debit"]))
        finally:
            db.close()
        self.assertEqual(ledger_salaries, GROSS)
        expenses = {row["category"]: Decimal(str(row["amount"])) for row in pl["expenses"]}
        self.assertEqual(expenses["salaries"], GROSS)                       # not the net 3788.98
        # the month holds this pay and nothing else, plus the employer's own insurance share on top of it (12% here)
        employer = Decimal("597.60")
        self.assertEqual(Decimal(str(pl["total_expenses"])), GROSS + employer)
        self.assertEqual(Decimal(str(summary["pnl"]["salaries_recorded"])), GROSS)
        self.assertEqual(Decimal(str(summary["pnl"]["operating_expenses"])), GROSS + employer)

    def test_d_a_closed_month_with_an_old_payment_books_the_net_only_and_does_not_move(self):
        db = self.session()
        try:
            feb = ledger.trial_balance(ledger.journal(db, FEB, month_last(FEB)))
            closed = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == "2026-02").one()
        finally:
            db.close()
        self.assertEqual(closed.month, "2026-02")
        # the older payment has nothing withheld, so the month books the net only: no insurance, tax or advance lines
        self.assertEqual(rows_of(feb)["6100"]["debit"], float(NET))
        for code in ("2200", "2210", "1300"):
            self.assertNotIn(code, rows_of(feb))
        # and it is the same number before and after the month that books the gross was added
        self.assertEqual(feb, self.feb_before)


if __name__ == "__main__":
    unittest.main()
