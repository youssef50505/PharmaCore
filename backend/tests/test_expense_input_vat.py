"""The VAT inside an expense is input VAT, not a cost of the month (#2075).

A 1,140.00 utility bill with 14% VAT booked 1,140.00 to 6300 and nothing to 2100: the 140.00 the pharmacy had already
paid at the meter was charged to the profit and left out of the return, so the owner paid it twice. The ledger now books
the net to the expense account and the tax as a debit to the VAT payable, and the return claims it.

The numbers are hand-computed: 1,140.00 paid, 140.00 of tax inside it, so 1,000.00 of cost.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expense_vat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ev.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.analytics.report_extras_service import vat_report  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

TOTAL = Decimal("1140.00")
TAX = Decimal("140.00")
NET = Decimal("1000.00")
TODAY = clock.today()
MONTH = f"{TODAY.year:04d}-{TODAY.month:02d}"


def month_bounds(day):
    first = day.replace(day=1)
    nxt = (first + timedelta(days=32)).replace(day=1)
    return first, nxt - timedelta(days=1)


class ExpenseInputVat(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        """Each test starts with no expenses: these tests share one database and each one reads the whole month."""
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()

    def _add(self, **extra):
        body = {"branch_id": self.branch_id, "category": "utilities", "description": "electricity bill",
                "amount": float(TOTAL), "payment_method": "bank_transfer", "expense_date": TODAY.isoformat()}
        body.update(extra)
        return self.c.post("/api/finance/expenses", headers=self.h, json=body)

    def _entry(self, expense_id):
        first, last = month_bounds(TODAY)
        db = SessionLocal()
        try:
            return next(e for e in ledger.journal(db, first, last)
                        if e["source"] == "expenses" and e["memo"] == f"Expense #{expense_id} utilities")
        finally:
            db.close()

    def test_01_the_vat_inside_the_bill_is_input_vat_and_the_cost_is_the_net(self):
        r = self._add(tax_amount=float(TAX))
        self.assertEqual(r.status_code, 200, r.text)
        entry = self._entry(r.json()["id"])
        # 1,000.00 of cost, 140.00 against the VAT payable, 1,140.00 out of the bank
        self.assertEqual({c: (d, cr) for c, d, cr in entry["lines"]},
                         {"6300": (NET, Decimal("0")), "2100": (TAX, Decimal("0")), "1010": (Decimal("0"), TOTAL)})

    def test_02_the_return_claims_that_vat_instead_of_charging_it_twice(self):
        r = self._add(tax_amount=float(TAX))
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            report = vat_report(db, MONTH, None, db.get(User, self.admin_id))
        finally:
            db.close()
        self.assertEqual(Decimal(str(report["input_vat"])), TAX)
        self.assertTrue(report["input_vat_recorded"])
        # the payable is the output tax less what the month already paid: nothing else moved
        self.assertEqual(Decimal(str(report["net_vat_payable"])),
                         Decimal(str(report["net_tax_due"])) - TAX)

    def test_03_a_rate_alone_is_read_off_the_tax_inclusive_total(self):
        r = self._add(tax_rate=14)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            stored = Decimal(str(db.get(Expense, r.json()["id"]).tax_amount))
        finally:
            db.close()
        # 1,140.00 is the price with the tax in it: 14% of the net is 140.00, not 159.60 of a net of 1,140.00
        self.assertEqual(stored, TAX)
        self.assertEqual({c: (d, cr) for c, d, cr in self._entry(r.json()["id"])["lines"]},
                         {"6300": (NET, Decimal("0")), "2100": (TAX, Decimal("0")), "1010": (Decimal("0"), TOTAL)})

    def test_04_a_tax_bigger_than_the_expense_is_refused(self):
        r = self._add(tax_amount=float(TOTAL) + 1)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "expense_tax_over_amount")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Expense).count(), 0, "the refused request wrote no expense")
        finally:
            db.close()

    def test_05_the_cost_reports_read_the_net_and_the_cash_reads_the_whole_bill(self):
        """Two readers, two answers, both right: the P&L's expense line is the cost the ledger books to 6300 (the net),
        and the cash view is what left the bank (the whole 1,140.00). Before the split the P&L counted the VAT as a cost
        while the ledger booked it to 2100, so the two reports of the same month differed by exactly the tax."""
        from app.modules.analytics.report_extras_service import profit_loss
        from app.modules.finance.finance_service import finance_summary

        first, last = month_bounds(TODAY)

        def figures():
            db = SessionLocal()
            try:
                summary = finance_summary(db, db.get(User, self.admin_id), None, 0, first, last)
                report = profit_loss(db, MONTH, None, db.get(User, self.admin_id))
                rows = {r["code"]: r for r in ledger.trial_balance(ledger.journal(db, first, last))["accounts"]}
            finally:
                db.close()
            opex = report["total_expenses"]
            return (Decimal(str(summary["pnl"]["operating_expenses"])),
                    Decimal(str(summary["pnl"]["cash_net"])), Decimal(str(opex)),
                    Decimal(str(rows.get("6300", {"debit": 0})["debit"])))

        before_expense, before_cash, before_opex, before_6300 = figures()
        r = self._add(tax_amount=float(TAX))
        self.assertEqual(r.status_code, 200, r.text)
        after_expense, after_cash, after_opex, after_6300 = figures()

        # the cost of the month is the net, in the finance summary, in the P&L report and in the ledger's 6300
        self.assertEqual(after_expense - before_expense, NET)
        self.assertEqual(after_opex - before_opex, NET)
        self.assertEqual(after_6300 - before_6300, NET)
        # and the money that left the bank is the whole bill, tax included
        self.assertEqual(before_cash - after_cash, TOTAL)

    def test_06_an_expense_with_no_tax_books_exactly_as_before(self):
        r = self._add()
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual({c: (d, cr) for c, d, cr in self._entry(r.json()["id"])["lines"]},
                         {"6300": (TOTAL, Decimal("0")), "1010": (Decimal("0"), TOTAL)})
        db = SessionLocal()
        try:
            report = vat_report(db, MONTH, None, db.get(User, self.admin_id))
        finally:
            db.close()
        self.assertEqual(Decimal(str(report["input_vat"])), Decimal("0.00"), "no tax entered, no input VAT claimed")


if __name__ == "__main__":
    unittest.main()
