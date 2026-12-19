"""A supplier payment written as an expense row settles a payable; it is not a cost of the month.

The expense screen refused the category only after rows already existed: the ledger had no account for
`supplier_payment`, so it debited 6900 like any other cost, while the profit and loss and the drawer's read model
both leave the row out (it is money against a debt, and the purchase that created the debt is already on the books).
The ledger's net income therefore came out lower than the P&L by exactly the payment, and the one report that would
have shown the difference is the one that hides it.

Hand-computed, one box sold at 100.00 costing 25.00 and a drawer closed 3.00 short: 100 - 25 - 3 = 72.00 both ways.
A 30.00 supplier payment leaves the drawer and pays the payable down - 2000 debits 30.00, 1000 credits 30.00 - so the
profit does not move. The same 30.00 under a category the ledger has no account of its own for ("backup") stays a
cost of the month: booked to 6900, with the audit saying it was classified by default.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exp_sup_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'exp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, Expense, Sale, Shift, User  # noqa: E402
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


class SupplierPaymentExpenseTests(unittest.TestCase):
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
            _sale(db, "EXP-SUP-1", datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=10), 100.0, 25.0)
            db.add(Shift(branch_id=b.id, opened_by=u.id, closed_by=u.id,
                         opened_at=datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=8),
                         closed_at=datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=18),
                         opening_cash=0.0, expected_cash=100.0, counted_cash=97.0, difference=-3.0, status="closed"))
            db.commit()
            cls.user_id, cls.branch_id = u.id, b.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _figures(self):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            first = date(self.day.year, self.day.month, 1)
            last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            tb = ledger.trial_balance(ledger.journal(db, first, last, None))
            pl = profit_loss(db, self.month, None, admin)
        balances = {a["code"]: Decimal(str(a["balance"])) for a in tb["accounts"]}
        return tb, pl, balances

    def _expense(self, category, amount, method="cash"):
        with SessionLocal() as db:
            e = Expense(branch_id=self.branch_id, category=category, description=f"TEST {category}",
                        amount=amount, payment_method=method, expense_date=self.day, recorded_by=self.user_id)
            db.add(e)
            db.commit()
            return e.id

    def _drop(self, expense_id):
        with SessionLocal() as db:
            db.query(Expense).filter(Expense.id == expense_id).delete()
            db.commit()

    def test_a_supplier_payment_row_settles_the_payable_and_does_not_touch_the_profit(self):
        """30.00 out of the drawer against a supplier: 2000 debits 30.00, 1000 credits 30.00, profit stays 72.00."""
        expense_id = self._expense("supplier_payment", 30.0)
        try:
            tb, pl, balances = self._figures()
            self.assertEqual(tb["net_income"], 72.00, "a supplier payment is not a cost of the month")
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"],
                             "the P&L and the ledger must agree on a supplier payment")
            self.assertEqual(balances["2000"], Decimal("30.00"), "the payable is paid down by the payment")
            self.assertEqual(balances["1000"], Decimal("67.00"),
                             "100.00 rang up, 3.00 short in the drawer, 30.00 paid to the supplier")
            self.assertEqual(balances.get("6900", Decimal("0.00")), Decimal("0.00"),
                             "nothing about a payment belongs in miscellaneous expenses")
        finally:
            self._drop(expense_id)

    def test_the_arabic_name_of_the_supplier_payment_is_read_the_same_way(self):
        """The same row typed as 'سداد مورد' is the same payment, not a miscellaneous cost."""
        expense_id = self._expense("سداد مورد", 30.0)
        try:
            tb, pl, balances = self._figures()
            self.assertEqual(tb["net_income"], 72.00)
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], 72.00)
            self.assertEqual(balances["2000"], Decimal("30.00"))
            self.assertEqual(balances.get("6900", Decimal("0.00")), Decimal("0.00"))
        finally:
            self._drop(expense_id)

    def test_a_category_with_no_account_of_its_own_is_booked_to_6900_and_the_audit_says_so(self):
        """'other' is a real cost the API accepts and the chart has no account for: 6900, and one audit line.

        This used to be 'backup', which has had an account of its own (6810) since the drawer categories were split,
        so the row it booked was no longer a default at all."""
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch_id, "category": "other", "description": "TEST other",
            "amount": 30, "payment_method": "cash", "expense_date": self.day.isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        expense_id = r.json()["id"]
        try:
            tb, pl, balances = self._figures()
            self.assertEqual(balances["6900"], Decimal("30.00"), "a cost with no account of its own is miscellaneous")
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"])
            self.assertEqual(tb["net_income"], 42.00, "100 - 25 - 3 - 30 of backup")
            with SessionLocal() as db:
                row = (db.query(AuditLog)
                       .filter(AuditLog.action == "EXPENSE_CATEGORY_DEFAULTED", AuditLog.entity_id == str(expense_id))
                       .first())
            self.assertIsNotNone(row, "the audit must say the row was classified by default")
            self.assertIn("6900", row.details)
        finally:
            self._drop(expense_id)


if __name__ == "__main__":
    unittest.main()
