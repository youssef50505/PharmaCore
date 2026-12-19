"""Buying stock is a receipt, not an expense and not a drawer payment.

`purchase` (the expense screen) and `purchases` (the drawer) both booked stock bought for the pharmacy to 6900: the
goods became a cost of the month the moment they were paid for, the shelf never received them, and the profit fell by
the whole bill instead of by the cost of what was sold. Both spellings are refused by name now, and the answer says
where the purchase belongs - receiving its purchase order, which is what creates the batch and moves the inventory.

The three drawer costs that used to share "other expenses" (supplies, transport, backup) each have their own account,
so the owner can see where the money went. Their totals do not move: they were a cost of the month before and they
still are.

Hand-computed, one box sold at 100.00 costing 25.00 and a drawer closed 3.00 short: 100 - 25 - 3 = 72.00 both ways;
three 100.00 costs on their own lines leave the profit at 100 - 25 - 3 - 300 = -228.00 and the ledger and the P&L
agree on it.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_purchase_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'p.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Sale, Shift, User  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PurchaseNeedsReceiptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.day = clock.today() - timedelta(days=400)
            cls.month = f"{cls.day.year:04d}-{cls.day.month:02d}"
            u = db.query(User).filter(User.username == "admin").first()
            b = db.query(Branch).first()
            db.add(Sale(invoice_number="PUR-1", branch_id=b.id, cashier_id=u.id, subtotal=100.0, total_amount=100.0,
                        tax_amount=0.0, total_cost=25.0, status="completed", payment_method="cash",
                        created_at=datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=10)))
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
        return tb, pl, {a["code"]: Decimal(str(a["balance"])) for a in tb["accounts"]}

    def test_the_expense_screen_turns_a_purchase_away_and_says_where_it_goes(self):
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch_id, "category": "purchase", "description": "stock bought for the shelf",
            "amount": 500, "payment_method": "cash", "expense_date": self.day.isoformat()})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "purchase_needs_receipt")
        ar = self.c.post("/api/finance/expenses", headers={**self.h, "X-UI-Lang": "ar"}, json={
            "branch_id": self.branch_id, "category": "purchase", "description": "stock bought for the shelf",
            "amount": 500, "payment_method": "cash", "expense_date": self.day.isoformat()})
        self.assertIn("استلام أمر الشراء", ar.json()["detail"], "the answer has to name the receiving path in Arabic")

    def test_a_drawer_payment_cannot_buy_stock(self):
        r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": self.branch_id, "opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        try:
            got = self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h, json={
                "category": "purchases", "description": "stock for the shelf", "amount": 500})
            self.assertEqual(got.status_code, 400, got.text)
            self.assertEqual(got.json()["code"], "purchase_needs_receipt")
        finally:
            self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h,
                        json={"counted_cash": 500, "difference_reason": "", "notes": "", "close_reason": "test"})

    def test_an_old_purchase_row_can_still_be_corrected(self):
        """A row written before the category was refused keeps its category: the owner can fix its amount."""
        with SessionLocal() as db:
            e = Expense(branch_id=self.branch_id, category="purchase", description="old stock row", amount=500.0,
                        payment_method="cash", expense_date=self.day, recorded_by=self.user_id)
            db.add(e)
            db.commit()
            expense_id = e.id
        try:
            got = self.c.put(f"/api/finance/expenses/{expense_id}", headers=self.h, json={
                "branch_id": self.branch_id, "category": "purchase", "description": "old stock row corrected",
                "amount": 480, "payment_method": "cash", "expense_date": self.day.isoformat()})
            self.assertEqual(got.status_code, 200, got.text)
            self.assertEqual(got.json()["amount"], 480.0)
        finally:
            with SessionLocal() as db:
                db.query(Expense).filter(Expense.id == expense_id).delete()
                db.commit()

    def test_supplies_transport_and_backup_each_get_their_own_line(self):
        ids = []
        with SessionLocal() as db:
            for cat in ("supplies", "transport", "backup"):
                e = Expense(branch_id=self.branch_id, category=cat, description=f"TEST {cat}", amount=100.0,
                            payment_method="cash", expense_date=self.day, recorded_by=self.user_id)
                db.add(e)
                db.flush()
                ids.append(e.id)
            db.commit()
        try:
            tb, pl, bal = self._figures()
            self.assertEqual(bal["6700"], Decimal("100.00"), "supplies")
            self.assertEqual(bal["6800"], Decimal("100.00"), "transport")
            self.assertEqual(bal["6810"], Decimal("100.00"), "backup")
            self.assertEqual(bal.get("6900", Decimal("0.00")), Decimal("0.00"), "nothing left in other expenses")
            self.assertEqual(tb["net_income"], -228.00, "100 - 25 - 3 - 300")
            self.assertEqual(pl["info"]["net_profit_before_estimated_payroll"], tb["net_income"])
            self.assertEqual(pl["total_expenses"], 303.00, "300.00 of costs and the 3.00 drawer shortage")
        finally:
            with SessionLocal() as db:
                db.query(Expense).filter(Expense.id.in_(ids)).delete(synchronize_session=False)
                db.commit()


if __name__ == "__main__":
    unittest.main()
