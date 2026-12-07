"""Customer debt in the ledger: credit sales owe 1100, customer payments and credit refunds clear it, and the balance
agrees with the customers' own debt balances."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Customer, CustomerPayment, PartyOpeningBalance, Sale, SaleReturn, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LedgerReceivablesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            db.query(Customer).update({"debt_balance": 0.0})  # the seed customers are not part of this scenario
            # nor are their opening rows: with those present the aggregate receivables opening is itemised and the
            # endpoint refuses to set it here
            db.query(PartyOpeningBalance).delete()
            cust = Customer(name_en="Debtor", phone="01000000001", debt_balance=7)
            db.add(cust)
            db.flush()
            mk = lambda inv, total, tax, paid, status, day, refunded_day=None: Sale(
                invoice_number=inv, branch_id=br.id, cashier_id=admin.id, customer_id=cust.id, subtotal=total - tax, tax_amount=tax,
                total_amount=total, total_cost=60 if total == 114 else 0, status=status, payment_method="credit", amount_paid=paid,
                created_at=datetime(2019, 4, day, 10),
                # a hand-made row in this fixture, given `refunded_at` because the sale-day fallback is gone (#2154):
                # the day the money went back, which the refund flow writes - with no day it cannot be reversed
                refunded_at=datetime(2019, 4, refunded_day, 10) if refunded_day else None)
            sale = mk("AR-1", 114, 14, 40, "completed", 3)
            db.add(sale)
            db.add(mk("AR-2", 50, 0, 0, "refunded", 8, refunded_day=8))  # refunded whole on its own day: nets to nothing
            db.flush()
            # half of the credit sale comes back: the unpaid debt is cancelled first, no cash goes out
            db.add(SaleReturn(sale_id=sale.id, branch_id=br.id, user_id=admin.id, refund_method="credit", refund_amount=57,
                              created_at=datetime(2019, 4, 4, 12)))
            db.add(CustomerPayment(customer_id=cust.id, branch_id=br.id, user_id=admin.id, amount=10, method="cash",
                                   created_at=datetime(2019, 4, 5, 12)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    def test_a_credit_sale_owes_only_the_unpaid_part_and_the_books_balance(self):
        j = self.c.get("/api/ledger/journal?date_from=2019-04-03&date_to=2019-04-03", headers=self.h).json()
        sale = next(e for e in j["entries"] if e["source"] == "sales")
        lines = {l["account"]: l for l in sale["lines"]}
        self.assertEqual(lines["1000"]["debit"], 40.0)
        self.assertEqual(lines["1100"]["debit"], 74.0)
        self.assertNotIn("1010", lines)  # a credit sale is not a bank receipt
        tb = self.c.get("/api/ledger/trial-balance?date_from=2019-04-01&date_to=2019-04-30", headers=self.h).json()
        self.assertTrue(tb["balanced"])

    def test_b_payment_and_credit_return_clear_the_debt_and_it_matches_the_customers(self):
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-04-30", headers=self.h).json()
        amounts = {a["code"]: a["amount"] for a in b["assets"]}
        self.assertEqual(amounts["1100"], 74 - 57 - 10)   # sale debt - returned debt - paid in
        self.assertEqual(amounts["1000"], 40 + 10)        # down payment + the cash collected, nothing refunded in cash
        self.assertTrue(b["balanced"])
        r = self.c.get("/api/ledger/reconciliation?as_of=2019-04-30", headers=self.h).json()
        self.assertEqual(r["receivables"], {"ledger": 7.0, "customers": 7.0, "difference": 0.0, "matches": True})

    def test_c_opening_receivables_are_entered_by_the_owner_and_start_the_balance(self):
        body = {"as_of": "2019-04-01", "cash": 0, "receivables": 100}
        out = self.c.put("/api/ledger/opening-balances", headers=self.h, json=body).json()
        self.assertEqual(out["receivables"], 100.0)
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-04-30", headers=self.h).json()
        self.assertEqual({a["code"]: a["amount"] for a in b["assets"]}["1100"], 107.0)
        self.assertTrue(b["balanced"])


if __name__ == "__main__":
    unittest.main()
