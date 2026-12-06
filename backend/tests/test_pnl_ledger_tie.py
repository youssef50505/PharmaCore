"""Reports: the profit and loss ties to the ledger.

A closed shift's drawer difference and a handover count's difference are booked to 6600 (shortage) and 4700
(overage) against cash, but they are not Expense rows. The P&L read sales and the Expense table only, so it
never saw them and the two reports disagreed by exactly the drawer variance. The trial-balance docstring
promises net_income equals the profit and loss before payroll estimates, so the P&L is the one that was wrong."""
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
from app.models import Branch, Sale, Shift, ShiftHandover, User  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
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
