"""Paying the insurance and tax authority closes what the payroll books owe, without charging the cost twice.

Hand-computed to the piaster: a payroll of gross 5000.00 with employee insurance 550.00 (11%), income tax 300.00
(10% of 5000.00 - 450.00 exempt - 550.00 insurance, above the first 1000.00) and an advance installment of 200.00 pays
a net of 3950.00 and credits 2200 550.00 and 2210 300.00. Remitting 850.00 debits both to zero, leaves the salaries line
at 5000.00, and the balance sheet balanced. A second case adds the employer's own share (10% = 500.00 on 2220) and
remits it too, so the third account is proven. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_statutory_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'st.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, Expense, PayrollPayment, User  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.finance.finance_service import finance_summary  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

MONTH = "2026-03"
MAR = date(2026, 3, 1)
END = date(2026, 3, 31)
GROSS = Decimal("5000.00")
INSURANCE = Decimal("550.00")
TAX = Decimal("300.00")
ADVANCE = Decimal("200.00")
NET = Decimal("3950.00")
DUES = INSURANCE + TAX  # 850.00


def rates(employer_pct: str) -> dict:
    return {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": employer_pct,
            "payroll_insurance_floor": "0", "payroll_insurance_ceiling": "0", "payroll_tax_exempt_monthly": "450",
            "payroll_tax_brackets": '[{"up_to":1000,"pct":0},{"up_to":null,"pct":10}]'}


def scheduled(start=MAR, end=END, days=26):
    """26 worked days of 8 hours = the 208-hour divisor, so the pay is the salary exactly and no overtime."""
    d, out = start, []
    while d <= end:
        if d.weekday() != 4:
            out.append(d)
        d += timedelta(days=1)
    return out[:days]


def rows_of(tb: dict) -> dict:
    return {r["code"]: r for r in tb["accounts"]}


def liabilities_of(bs: dict) -> dict:
    return {r["code"]: r["amount"] for r in bs["liabilities"]}


class _Payroll(unittest.TestCase):
    """A seeded shop with one pay in March 2026 and nothing else in the month, and the client that pays it."""

    employer_pct = "0"

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            # the month holds this pay and nothing else, so its expense total is the pay itself
            db.query(Expense).filter(Expense.expense_date >= MAR, Expense.expense_date <= END).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.allowance, u.shift_schedule, u.weekly_off = 5000.0, 0.0, "09:00-17:00", "friday"
            u.created_at = datetime(2026, 3, 1)
            u.overtime_limit_hours, u.overtime_multiplier = 0.0, 1.5
            for d in scheduled():
                start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start,
                                  check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
            # A month with no attendance rows now pays that month's salary (#1582), so the other seeded staff would
            # each add a pay and its statutory accrual to a month this test says holds one pay and nothing else.
            db.query(User).filter(User.id != u.id).update({User.salary: 0.0, User.allowance: 0.0},
                                                         synchronize_session=False)
            cls.user_id, cls.branch_id = u.id, u.branch_id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        assert cls.c.put("/api/settings", json={"settings": rates(cls.employer_pct)}, headers=cls.h).status_code == 200
        r = cls.c.post("/api/advances", headers=cls.h,
                       json={"user_id": cls.user_id, "amount": 400.0, "advance_date": "2026-03-05", "installments": 2})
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

    def dues(self) -> dict:
        r = self.c.get("/api/ledger/statutory-dues", headers=self.h)
        assert r.status_code == 200, r.text
        return r.json()

    def settle(self, amount, **kw):
        body = {"amount": amount, "payment_method": "bank_transfer", **kw}
        return self.c.post("/api/ledger/statutory-dues/settlements", headers=self.h, json=body)


class StatutorySettlement(_Payroll):
    employer_pct = "0"

    def test_01_the_run_credits_2200_and_2210_and_nothing_clears_them_yet(self):
        db = self.session()
        try:
            entry = next(e for e in ledger.journal(db, MAR, END)
                         if e["source"] == "expenses" and e["memo"] == f"Expense #{self.expense_id} salaries (gross pay)")
            tb = ledger.trial_balance(ledger.journal(db, MAR, END))
        finally:
            db.close()
        self.assertEqual({c: (d, cr) for c, d, cr in entry["lines"]},
                         {"6100": (GROSS, Decimal("0")), "1010": (Decimal("0"), NET),
                          "2200": (Decimal("0"), INSURANCE), "2210": (Decimal("0"), TAX), "1300": (Decimal("0"), ADVANCE)})
        rows = rows_of(tb)
        self.assertEqual(rows["2200"]["balance"], -float(INSURANCE))  # credit side: owed
        self.assertEqual(rows["2210"]["balance"], -float(TAX))
        due = self.dues()
        self.assertEqual(due["total_outstanding"], float(DUES))
        # the owner sees what each account still owes, not one lumped figure: 550.00 insurance and 300.00 tax apart
        self.assertEqual([(r["code"], r["outstanding"]) for r in due["payables"]],
                         [("2200", float(INSURANCE)), ("2210", float(TAX)), ("2220", 0.0)])

    def test_02_more_than_is_owed_is_refused_and_the_balance_stays(self):
        r = self.settle(900.0)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "settlement_exceeds_balance")
        self.assertIn("850.00", r.json()["detail"])
        self.assertEqual(self.dues()["total_outstanding"], float(DUES))

    def test_03_a_closed_month_refuses_the_remittance_and_names_the_month(self):
        self.assertEqual(self.c.post("/api/ledger/periods/2026-03/close", headers=self.h, json={"note": ""}).status_code, 200)
        r = self.settle(100.0, paid_on="2026-03-31")
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        self.assertIn("2026-03", r.json()["detail"])
        # and the payables are untouched: nothing was posted for the refused remittance
        self.assertEqual(self.dues()["total_outstanding"], float(DUES))
        r = self.c.post("/api/ledger/periods/2026-03/reopen", headers=self.h, json={"reason": "testing the remittance"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_04_a_partial_remittance_closes_2200_and_leaves_the_rest_payable(self):
        # 500.00 to the insurance office alone: the split is decided by the person paying, never by account order
        r = self.settle(500.0, paid_on="2026-03-31", authority="insurance")
        self.assertEqual(r.status_code, 200, r.text)
        after = r.json()["outstanding"]
        # 500.00 of the 550.00 insurance withheld is closed; the other 50.00 and the whole 300.00 tax are still owed
        self.assertEqual(after["insurance"], 50.0)
        self.assertEqual(after["tax"], float(TAX))
        self.assertEqual(after["total"], 350.0)
        self.assertEqual(r.json()["settlement"]["insurance"], 500.0)
        self.assertEqual(r.json()["settlement"]["tax"], 0.0)
        db = self.session()
        try:
            tb = ledger.trial_balance(ledger.journal(db, MAR, END))
        finally:
            db.close()
        rows = rows_of(tb)
        self.assertEqual(rows["2200"]["balance"], -50.0)
        self.assertEqual(rows["2210"]["balance"], -float(TAX))

    def test_05_the_rest_clears_all_three_and_the_salaries_line_stays_5000(self):
        # the rest, split as the receipts say: 50.00 of insurance left over and the whole 300.00 of tax
        r = self.settle(350.0, paid_on="2026-03-31", insurance_amount=50.0, tax_amount=300.0)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["outstanding"]["total"], 0.0)
        db = self.session()
        try:
            tb = ledger.trial_balance(ledger.journal(db, MAR, END))
            bs = ledger.balance_sheet(db, END)
            admin = db.get(User, self.admin_id)
            summary = finance_summary(db, admin, None, 0, MAR, END)
        finally:
            db.close()
        rows = rows_of(tb)
        for code in ("2200", "2210", "2220"):
            self.assertEqual(rows.get(code, {"balance": 0})["balance"], 0, code)
        self.assertTrue(tb["balanced"])
        self.assertTrue(bs["balanced"])
        self.assertEqual(liabilities_of(bs)["2200"], 0.0)
        self.assertEqual(liabilities_of(bs)["2210"], 0.0)
        # the remittance is not a cost: the salaries line and the period's expenses are the gross, not the gross plus 850
        self.assertEqual(summary["pnl"]["salaries_recorded"], float(GROSS))
        self.assertEqual(summary["pnl"]["operating_expenses"], float(GROSS))
        self.assertEqual(rows["6100"]["debit"], float(GROSS))
        # and nothing is left to remit
        r = self.settle(1.0)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "no_statutory_dues")

    def test_06_a_remittance_out_of_the_drawer_credits_the_cash_account(self):
        # April carries its own pay, so the cash path is checked on its own without touching March's figures
        apr = date(2026, 4, 30)
        db = self.session()
        try:
            exp = Expense(branch_id=self.branch_id, category="salaries", description="Payroll 2026-04",
                          amount=float(NET), payment_method="cash", expense_date=apr)
            db.add(exp)
            db.flush()
            db.add(PayrollPayment(month="2026-04", user_id=self.user_id, amount=float(NET), payment_method="cash",
                                  expense_id=exp.id, paid_by=self.admin_id, paid_at=datetime(2026, 4, 30, 12),
                                  insurance_withheld=float(INSURANCE), tax_withheld=float(TAX), advance_booked=0.0))
            db.commit()
            exp_id = exp.id
        finally:
            db.close()
        r = self.c.post("/api/ledger/statutory-dues/settlements", headers=self.h,
                        json={"amount": float(DUES), "insurance_amount": float(INSURANCE),
                              "tax_amount": float(TAX), "payment_method": "cash", "paid_on": "2026-04-30"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["outstanding"]["total"], 0.0)
        sid = r.json()["settlement"]["id"]
        db = self.session()
        try:
            entry = next(e for e in ledger.journal(db, MAR, date(2026, 4, 30))
                         if e["source"] == "statutory_settlements" and e["memo"] == f"Statutory remittance #{sid}")
        finally:
            db.close()
        # cash out of the drawer: the money account 1000 is credited, and the two payables debited, nothing else
        self.assertEqual(entry["date"], apr)
        self.assertEqual({c: (d, cr) for c, d, cr in entry["lines"]},
                         {"2200": (INSURANCE, Decimal("0")), "2210": (TAX, Decimal("0")), "1000": (Decimal("0"), DUES)})
        self.assertIsNotNone(exp_id)


class StatutorySettlementEmployerShare(_Payroll):
    employer_pct = "10"
    EMPLOYER = Decimal("500.00")  # 10% of the 5000.00 gross

    def test_01_the_employer_share_accrues_on_2220_and_is_remitted_with_the_rest(self):
        self.assertEqual(self.dues()["payables"][2]["outstanding"], float(self.EMPLOYER))
        r = self.settle(float(DUES + self.EMPLOYER), paid_on="2026-03-31", insurance_amount=float(INSURANCE),
                        tax_amount=float(TAX), employer_amount=float(self.EMPLOYER))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["outstanding"], {"insurance": 0.0, "tax": 0.0, "employer": 0.0, "total": 0.0})
        self.assertEqual(r.json()["settlement"]["employer"], float(self.EMPLOYER))
        db = self.session()
        try:
            rows = rows_of(ledger.trial_balance(ledger.journal(db, MAR, END)))
            bs = ledger.balance_sheet(db, END)
        finally:
            db.close()
        for code in ("2200", "2210", "2220"):
            self.assertEqual(rows.get(code, {"balance": 0})["balance"], 0, code)
        self.assertTrue(bs["balanced"])
        self.assertEqual(liabilities_of(bs)["2220"], 0.0)


if __name__ == "__main__":
    unittest.main()

class StatutorySettlementDrawer(_Payroll):
    """A cash remittance leaves the till, so the drawer and the day sheet must show it.

    The critic's numbers: a 1,000.00 drawer, a 200.00 cash remittance to the authority. The ledger credits cash 200.00,
    so the count must expect 800.00 and the day's recorded cash must fall by 200.00. A bank remittance moves neither.
    """
    employer_pct = "0"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch_id, "opening_cash": 1000})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]

    def figures(self):
        from app.models import Shift
        from app.modules.pos.shift_read_model import shift_figures
        db = self.session()
        try:
            return shift_figures(db, db.get(Shift, self.shift_id))
        finally:
            db.close()

    def sheet(self, day):
        from app.modules.pos.daily_closing_service import build_closing
        db = self.session()
        try:
            return build_closing(db, day, self.branch_id)
        finally:
            db.close()

    def test_01_a_cash_remittance_lowers_the_drawer_and_the_day_sheet_by_200(self):
        from app.core import clock
        today = clock.today()
        before_fig = self.figures()
        before_sheet = self.sheet(today)
        self.assertEqual(Decimal(str(before_fig["expected_cash"])), Decimal("1000.00"))

        r = self.c.post("/api/ledger/statutory-dues/settlements", headers=self.h,
                        json={"amount": 200.0, "authority": "insurance", "payment_method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)

        after_fig = self.figures()
        after_sheet = self.sheet(today)
        # the 200.00 walked out of this till: the count expects 800.00, not 1,000.00
        self.assertEqual(Decimal(str(after_fig["expected_cash"])), Decimal("800.00"))
        self.assertEqual(Decimal(str(after_fig["cash_statutory_settlements"])), Decimal("200.00"))
        # and the day sheet agrees instead of reporting a 200.00 difference nothing explains
        self.assertEqual(Decimal(str(after_sheet["reconciliation"]["net_cash_recorded"])),
                         Decimal(str(before_sheet["reconciliation"]["net_cash_recorded"])) - Decimal("200.00"))
        self.assertEqual(after_sheet["statutory_settlements"], {"count": 1, "cash": 200.0})

    def test_02_a_bank_remittance_moves_neither_the_drawer_nor_the_day_sheet(self):
        from app.core import clock
        today = clock.today()
        before_fig = self.figures()
        before_sheet = self.sheet(today)
        r = self.settle(150.0, authority="insurance")  # bank_transfer, the default in settle()
        self.assertEqual(r.status_code, 200, r.text)
        after_fig = self.figures()
        after_sheet = self.sheet(today)
        self.assertEqual(Decimal(str(after_fig["expected_cash"])), Decimal(str(before_fig["expected_cash"])))
        self.assertEqual(Decimal(str(after_fig["cash_statutory_settlements"])),
                         Decimal(str(before_fig["cash_statutory_settlements"])))
        self.assertEqual(Decimal(str(after_sheet["reconciliation"]["net_cash_recorded"])),
                         Decimal(str(before_sheet["reconciliation"]["net_cash_recorded"])))
        self.assertEqual(after_sheet["statutory_settlements"], before_sheet["statutory_settlements"])


class StatutorySettlementOutsideShifts(_Payroll):
    """A cash remittance no drawer can own must name itself on the day sheet and unbalance the day, like an expense.

    The critic's finding: the day's recorded cash fell by the remittance but the export showed no line for it and
    `balanced` stayed true, while the same cash paid as an expense both named itself and unbalanced the day.
    """
    employer_pct = "0"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # a clean day: the demo shop's own sales were written before any drawer existed, so they would leave the day
        # unbalanced for a reason that is not under test here
        from sqlalchemy import text
        from app.core import clock
        db = SessionLocal()
        try:
            lo = datetime.combine(clock.today(), datetime.min.time())
            db.execute(text("DELETE FROM sale_items WHERE sale_id IN "
                            "(SELECT id FROM sales WHERE branch_id = :b AND created_at >= :lo)"),
                       {"b": cls.branch_id, "lo": lo})
            db.execute(text("DELETE FROM sales WHERE branch_id = :b AND created_at >= :lo"),
                       {"b": cls.branch_id, "lo": lo})
            db.commit()
        finally:
            db.close()
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch_id, "opening_cash": 1000})
        assert r.status_code == 200, r.text
        cls.shift_id = r.json()["id"]
        # counted exactly, so the day balances until something is recorded outside the drawer
        r = cls.c.post(f"/api/shifts/{cls.shift_id}/close", headers=cls.h, json={"counted_cash": 1000})
        assert r.status_code == 200, r.text

    def sheet(self):
        from app.modules.pos.daily_closing_service import build_closing
        from app.core import clock
        db = self.session()
        try:
            return build_closing(db, clock.today(), self.branch_id)
        finally:
            db.close()

    def export_rows(self, d):
        from app.modules.pos.daily_closing_service import closing_export_rows
        return closing_export_rows(d, ar=False)

    def outside_cash_at_8(self, model, **fields):
        """Cash written at 08:00, before the drawer opened at midday: no drawer can own it."""
        from app.core import clock
        db = self.session()
        try:
            db.add(model(branch_id=self.branch_id, shift_id=None, payment_method="cash",
                         paid_at=datetime.combine(clock.today(), datetime.min.time()).replace(hour=8), **fields))
            db.commit()
        finally:
            db.close()

    def test_01_a_remittance_outside_every_shift_names_itself_and_unbalances_the_day(self):
        from app.models import StatutorySettlement
        before = self.sheet()
        self.assertTrue(before["reconciliation"]["balanced"], before["reconciliation"])
        self.outside_cash_at_8(StatutorySettlement, amount=200.0, insurance_amount=200.0, tax_amount=0.0,
                               employer_amount=0.0, paid_by=self.admin_id)
        after = self.sheet()
        r = after["reconciliation"]
        # the day's recorded cash falls by it, exactly as a cash expense would
        self.assertEqual(Decimal(str(r["net_cash_recorded"])),
                         Decimal(str(before["reconciliation"]["net_cash_recorded"])) - Decimal("200.00"))
        # and it names itself in the reconciliation and on the export, instead of moving a total silently
        self.assertEqual(Decimal(str(r["cash_statutory_settlements_outside_shifts"])), Decimal("200.00"))
        rows = {row[0]: row for row in self.export_rows(after)}
        self.assertIn("Cash remittances to the authority outside any shift", rows)
        self.assertEqual(rows["Cash remittances to the authority outside any shift"][1], "200.00")
        self.assertIn("Cash paid to the insurance and tax authority", rows)
        self.assertEqual(rows["Cash paid to the insurance and tax authority"][1], "200.00")
        # a day with cash recorded outside every drawer is not a balanced day
        self.assertFalse(r["balanced"])

    def test_02_the_same_cash_paid_as_an_expense_is_treated_the_same_way(self):
        from app.models import Expense
        from app.core import clock
        db = self.session()
        try:
            db.add(Expense(branch_id=self.branch_id, shift_id=None, category="other", description="outside expense",
                           amount=200.0, payment_method="cash", expense_date=clock.today(),
                           created_at=datetime.combine(clock.today(), datetime.min.time()).replace(hour=8)))
            db.commit()
        finally:
            db.close()
        d = self.sheet()
        r = d["reconciliation"]
        self.assertEqual(Decimal(str(r["cash_expenses_outside_shifts"])), Decimal("200.00"))
        self.assertFalse(r["balanced"])  # the same verdict the remittance got
        rows = {row[0]: row for row in self.export_rows(d)}
        self.assertEqual(rows["Cash expenses outside any shift"][1], "200.00")
