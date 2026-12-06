"""Randomized double-entry property test: after every operation of a random walk across the money
surface (cash/credit sales, debt payments, expenses, purchase orders and receipts, supplier
payments, advances), the books must satisfy the accounting invariants, not just look plausible:

  1. every journal entry balances (sum of its debits == sum of its credits),
  2. the trial balance balances (total_debit == total_credit, `balanced` true),
  3. the balance sheet balances (assets == liabilities + equity, `balanced` true),
  4. at the end, the P&L's `net_profit_before_estimated_payroll` equals the trial balance
     `net_income` for the same window (the ledger docstring promises this tie).

Deterministic seed. Isolated temporary SQLite database."""
import os
import random
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal

from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_de_recon_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'de_recon.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import D  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()
FIRST = (clock.today() - timedelta(days=40)).isoformat()
LAST = clock.today().isoformat()


class DoubleEntryRandomized(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500.0})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.rng = random.Random(20261204)

    def journal(self):
        r = self.c.get(f"/api/ledger/journal?date_from={FIRST}&date_to={LAST}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["entries"]

    def tb(self):
        r = self.c.get(f"/api/ledger/trial-balance?date_from={FIRST}&date_to={LAST}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sheet(self):
        r = self.c.get(f"/api/ledger/balance-sheet?as_of={LAST}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def assert_invariants(self, step):
        for e in self.journal():
            d = sum((D(str(l["debit"])) for l in e["lines"]), Decimal("0"))
            cr = sum((D(str(l["credit"])) for l in e["lines"]), Decimal("0"))
            self.assertEqual(d, cr, f"step {step}: unbalanced entry {e['source']} {e['memo']}: {d} != {cr}")
        tb = self.tb()
        self.assertTrue(tb["balanced"], f"step {step}: trial balance not balanced {tb['total_debit']} != {tb['total_credit']}")
        self.assertEqual(D(str(tb["total_debit"])), D(str(tb["total_credit"])), f"step {step}")
        sh = self.sheet()
        self.assertTrue(sh["balanced"], f"step {step}: balance sheet out of balance")

    def mk_medicine(self, i, price, cost, qty):
        db = SessionLocal()
        try:
            m = Medicine(name_en=f"DE Recon {i}", name_ar=f"دواء {i}", barcode=f"DEREC{i}",
                         purchase_price=cost, selling_price=price, min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"DE-{i}", quantity=qty,
                                 purchase_price=cost, expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            return m.id
        finally:
            db.close()

    def sale(self, med, method, cust=None):
        body = {"branch_id": 1, "payment_method": method, "amount_paid": 100000,
                "items": [{"medicine_id": med, "quantity": self.rng.randint(1, 3)}]}
        if cust:
            body["customer_id"] = cust
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_random_walk_books_always_balance(self):
        meds = [self.mk_medicine(i, price, 10, 100) for i, price in enumerate((25, 40, 60))]
        r = self.c.post("/api/customers", headers=self.h, json={"name_en": "DE Cust", "phone": "01311112222", "address": "1 St"})
        self.assertEqual(r.status_code, 200, r.text)
        cust = r.json()["id"]
        r = self.c.post("/api/suppliers", headers=self.h, json={"name_en": "DE Supplier", "name_ar": "مورد"})
        self.assertEqual(r.status_code, 200, r.text)
        sup = r.json()["id"]
        self.assert_invariants("setup")

        for step in range(40):
            op = self.rng.choice(["cash", "credit", "pay_debt", "expense", "po", "pay_supplier", "advance"])
            if op == "cash":
                self.sale(self.rng.choice(meds), "cash")
            elif op == "credit":
                self.sale(self.rng.choice(meds), "credit", cust)
            elif op == "pay_debt":
                st = self.c.get(f"/api/customers/{cust}", headers=self.h)
                due = D(str(st.json().get("balance_due", 0)))
                if due > 0:
                    amt = float(min(due, D(self.rng.randint(1, 50))))
                    r = self.c.post(f"/api/customers/{cust}/payments", headers=self.h,
                                    json={"amount": amt, "payment_method": "cash", "branch_id": 1})
                    self.assertEqual(r.status_code, 200, r.text)
            elif op == "expense":
                r = self.c.post("/api/finance/expenses", headers=self.h,
                                json={"branch_id": 1, "category": "other", "description": f"de expense {step}",
                                      "amount": self.rng.randint(1, 200), "payment_method": "cash"})
                self.assertEqual(r.status_code, 200, r.text)
            elif op == "po":
                qty = self.rng.randint(1, 20)
                r = self.c.post("/api/purchases", headers=self.h,
                                json={"supplier_id": sup, "branch_id": 1,
                                      "items": [{"medicine_id": self.rng.choice(meds), "quantity_ordered": qty, "unit_cost": 10}]})
                self.assertEqual(r.status_code, 200, r.text)
                po = r.json()["id"]
                item_id = next(p for p in self.c.get("/api/purchases", headers=self.h).json() if p["id"] == po)["items"][0]["id"]
                r = self.c.post(f"/api/purchases/{po}/receive", headers=self.h,
                                json={"items": [{"item_id": item_id, "quantity_received": qty,
                                                 "batch_number": f"B{step}", "expiry_date": EXPIRY}]})
                self.assertEqual(r.status_code, 200, r.text)
            elif op == "pay_supplier":
                st = self.c.get(f"/api/suppliers/{sup}/statement", headers=self.h)
                due = D(str(st.json().get("balance_due", 0)))
                if due > 0:
                    amt = float(min(due, D(self.rng.randint(1, 100))))
                    r = self.c.post("/api/suppliers/payments", headers=self.h,
                                    json={"supplier_id": sup, "amount": amt, "payment_method": "cash", "branch_id": 1})
                    self.assertEqual(r.status_code, 200, r.text)
            elif op == "advance":
                r = self.c.post("/api/advances", headers=self.h,
                                json={"user_id": 2, "amount": self.rng.randint(10, 300),
                                      "advance_date": clock.today().isoformat(), "installments": self.rng.randint(1, 4), "note": "de walk"})
                self.assertIn(r.status_code, (200, 201), r.text)
            self.assert_invariants(step)

        entries = self.journal()
        self.assertGreaterEqual(len(entries), 40, "the walk must leave a non-trivial journal")
        # the P&L before the payroll estimate must equal the ledger's net income for the same window
        pnl = self.c.get(f"/api/reports/profit-loss?date_from={FIRST}&date_to={LAST}", headers=self.h)
        self.assertEqual(pnl.status_code, 200, pnl.text)
        body = pnl.json()
        info = body["info"]
        # the P&L reports a month, not the 40-day window the journal above covers, so the tie is made against the
        # trial balance for the window the P&L itself names - the promise is that the two agree for the same window
        month_tb = self.c.get(f"/api/ledger/trial-balance?date_from={body['date_from']}&date_to={body['date_to']}",
                              headers=self.h)
        self.assertEqual(month_tb.status_code, 200, month_tb.text)
        tb = month_tb.json()
        self.assertEqual(D(str(info["net_profit_before_estimated_payroll"])), D(str(tb["net_income"])),
                         f"P&L {info['net_profit_before_estimated_payroll']} != ledger net income {tb['net_income']}"
                         f" for {body['date_from']}..{body['date_to']}")


if __name__ == "__main__":
    unittest.main()
