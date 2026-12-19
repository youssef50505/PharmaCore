"""Reports: the profit and loss ties to the ledger.

A closed shift's drawer difference and a handover count's difference are booked to 6600 (shortage) and 4700
(overage) against cash, but they are not Expense rows. The P&L read sales and the Expense table only, so it
never saw them and the two reports disagreed by exactly the drawer variance. The trial-balance docstring
promises net_income equals the profit and loss before payroll estimates, so the P&L is the one that was wrong."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pnltie_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pnl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import AccountingPeriodClose, Branch, Expense, Sale, Shift, ShiftHandover, User  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.finance.period_close import list_closes  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _sale(db, inv, when, total, cost):
    b = db.query(Branch).first()
    u = db.query(User).filter(User.username == "admin").first()
    s = Sale(invoice_number=inv, branch_id=b.id, cashier_id=u.id, subtotal=total, total_amount=total, tax_amount=0,
             total_cost=cost, status="completed", payment_method="cash", created_at=when)
    db.add(s)
    db.flush()
    return s


class PnlLedgerTieTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # a quiet window long before the seed data, so only this invoice and this shift fall inside it
            cls.day = clock.today() - timedelta(days=400)
            cls.month = f"{cls.day.year:04d}-{cls.day.month:02d}"
            u = db.query(User).filter(User.username == "admin").first()
            b = db.query(Branch).first()
            _sale(db, "PNL-1", datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=10), 100.0, 25.0)
            cls.shift = Shift(branch_id=b.id, opened_by=u.id, closed_by=u.id,
                         opened_at=datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=8),
                         closed_at=datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=18),
                         opening_cash=0.0, expected_cash=100.0, counted_cash=97.0, difference=-3.0, status="closed")
            db.add(cls.shift)
            db.flush()
            cls.user_id, cls.branch_id, cls.shift_id = u.id, b.id, cls.shift.id
            db.commit()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _tie(self):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            first = date(self.day.year, self.day.month, 1)
            last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            tb = ledger.trial_balance(ledger.journal(db, first, last, None))
            pl = profit_loss(db, self.month, None, admin)
        return tb, pl

    def test_the_pnl_net_equals_the_ledger_net_income(self):
        """One box sold at 100.00 costing 25.00, one drawer closed 3.00 short: 72.00 both ways."""
        tb, pl = self._tie()
        self.assertEqual(tb["net_income"], 72.00)
        self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"],
                         "the P&L must tie to the ledger: a drawer shortage is booked to 6600 and an overage to 4700, "
                         "and the P&L never read either")

    def test_a_handover_count_is_a_drawer_variance_too(self):
        """A drawer counted at a handover posts to 6600/4700 the same way, and the P&L missed it the same way."""
        try:
            with SessionLocal() as db:
                db.add(ShiftHandover(shift_id=self.shift_id, from_user_id=self.user_id, to_user_id=self.user_id,
                                     counted_cash=5.0, expected_cash=3.0, difference=2.0,
                                     created_at=datetime.combine(self.day, datetime.min.time()) + timedelta(hours=12)))
                db.commit()
            tb, pl = self._tie()
            self.assertEqual(pl["drawer_variance"]["handover_overage"], 2.0)
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"])
        finally:
            with SessionLocal() as db:
                db.query(ShiftHandover).filter(ShiftHandover.shift_id == self.shift_id).delete()
                db.commit()

    def test_an_overage_raises_the_profit_the_way_the_ledger_books_it(self):
        """4700 is income: a drawer over by 4.00 instead of short by 3.00 still ties to the ledger."""
        try:
            with SessionLocal() as db:
                db.query(Shift).filter(Shift.id == self.shift_id).update({"difference": 4.0})
                db.commit()
            tb, pl = self._tie()
            self.assertEqual(pl["drawer_variance"]["shift_overage"], 4.0)
            self.assertEqual(pl["drawer_variance"]["shift_shortage"], 0.0)
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"])
        finally:
            with SessionLocal() as db:
                db.query(Shift).filter(Shift.id == self.shift_id).update({"difference": -3.0})
                db.commit()

    def test_an_expense_row_nets_the_same_way_in_the_pnl_and_in_the_ledger(self):
        """A month with an Expense row: 40.00 of rent out of the drawer. 100 - 25 - 3 - 40 = 32.00 both ways.

        The tie above was proven on a drawer variance, which is not an Expense row. Rent is: the P&L reads the
        Expense table and the ledger books each row to its category account against the money it left, so the two
        have to reach the same net (#1463)."""
        try:
            with SessionLocal() as db:
                db.add(Expense(branch_id=self.branch_id, category="rent", description="PNL rent",
                               amount=40.0, payment_method="cash", expense_date=self.day, recorded_by=self.user_id))
                db.commit()
            tb, pl = self._tie()
            self.assertEqual(pl["total_expenses"], 43.0, "the 3.00 drawer shortage and the 40.00 of rent")
            self.assertEqual(tb["net_income"], 32.00)
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"],
                             "the P&L and the ledger must net an Expense row the same way")
        finally:
            with SessionLocal() as db:
                db.query(Expense).filter(Expense.description == "PNL rent").delete()
                db.commit()

    def test_an_expense_paid_from_the_bank_nets_the_same_way_too(self):
        """The money account is not the point of the tie, but it is where a second mistake would hide: 1010, not 1000."""
        try:
            with SessionLocal() as db:
                db.add(Expense(branch_id=self.branch_id, category="utilities", description="PNL utilities",
                               amount=15.5, payment_method="bank", expense_date=self.day, recorded_by=self.user_id))
                db.commit()
            tb, pl = self._tie()
            self.assertEqual(pl["total_expenses"], 18.5)  # 3.00 shortage + 15.50 utilities
            self.assertEqual(tb["net_income"], 56.5)      # 100 - 25 - 3 - 15.50
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"])
        finally:
            with SessionLocal() as db:
                db.query(Expense).filter(Expense.description == "PNL utilities").delete()
                db.commit()

    # --- a month already closed with the old figures: flagged, never rewritten -----------------------------

    def _old_close(self, net_income: float) -> str:
        """A close as the old code wrote it: the summary holds a net that never saw the drawer variance."""
        summary = json.dumps({"revenue": 100.0, "tax_net": 0.0, "cogs": 25.0, "net_income": net_income,
                              "total_debit": 0.0, "total_credit": 0.0})
        with SessionLocal() as db:
            db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == self.month).delete()
            db.add(AccountingPeriodClose(month=self.month, closed_by=self.user_id, note="old close", summary=summary))
            db.commit()
        return summary

    def _closed(self) -> dict:
        with SessionLocal() as db:
            return {r["month"]: r for r in list_closes(db)}[self.month]

    def _stored_summary(self) -> str:
        with SessionLocal() as db:
            return db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == self.month).one().summary

    def test_a_closed_month_missing_a_shortage_reports_the_correction_and_is_not_rewritten(self):
        written = self._old_close(75.0)  # what the old P&L produced: 100 - 25, the 3.00 shortage unseen
        row = self._closed()
        self.assertEqual(row["summary"]["net_income"], 75.0)  # the stored figure is still the stored figure
        c = row["correction"]
        self.assertEqual(c["variance_shortage"], 3.0)
        self.assertEqual(c["variance_overage"], 0.0)
        self.assertEqual(c["stored_net_income"], 75.0)
        self.assertEqual(c["ledger_net_income"], 72.0)
        self.assertEqual(c["delta"], -3.0)
        self.assertEqual(self._stored_summary(), written)  # nothing in the database moved

    def test_a_closed_month_missing_an_overage_reports_it_in_the_other_direction(self):
        """4700 is income: the flag has to be able to say the month earned more than it stored."""
        try:
            with SessionLocal() as db:
                db.query(Shift).filter(Shift.id == self.shift_id).update({"difference": 4.0})
                db.commit()
            written = self._old_close(75.0)
            c = self._closed()["correction"]
            self.assertEqual(c["variance_overage"], 4.0)
            self.assertEqual(c["variance_shortage"], 0.0)
            self.assertEqual(c["ledger_net_income"], 79.0)
            self.assertEqual(c["delta"], 4.0)
            self.assertEqual(self._stored_summary(), written)
        finally:
            with SessionLocal() as db:
                db.query(Shift).filter(Shift.id == self.shift_id).update({"difference": -3.0})
                db.commit()

    def test_a_closed_month_with_no_drawer_variance_carries_no_correction_at_all(self):
        """Healthy months stay quiet: no correction object, so nothing noisy appears beside a correct figure."""
        try:
            with SessionLocal() as db:
                db.query(Shift).filter(Shift.id == self.shift_id).update({"difference": 0.0})
                db.commit()
            self._old_close(75.0)
            self.assertNotIn("correction", self._closed())
        finally:
            with SessionLocal() as db:
                db.query(Shift).filter(Shift.id == self.shift_id).update({"difference": -3.0})
                db.commit()
