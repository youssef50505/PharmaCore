"""A bank expense credits the bank and leaves the drawer alone.

The owner pays rent or a bill from the bank account while the drawer is open. If that expense were booked against
cash, the shift's expected cash would fall by money that never left the till, and the pharmacist would have to
explain a shortage on paper at close. The expense is a real expense of the month either way.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bank_expense_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bank_expense.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpenseBankMethodTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(Expense).delete()
            db.commit()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", json={"branch_id": cls.branch, "opening_cash": 100}, headers=cls.h)
        assert r.status_code == 200, r.text
        cls.drawer = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def expected_cash(self) -> Decimal:
        r = self.c.get("/api/shifts/current", headers=self.h, params={"branch_id": self.branch})
        self.assertEqual(r.status_code, 200, r.text)
        shift = r.json()["shift"]
        self.assertIsNotNone(shift, "the shift opened for this test should still be open")
        figures = shift.get("figures") or shift
        return Decimal(str(figures["expected_cash"]))

    def pay(self, method: str, amount: float, description: str) -> int:
        # the drawer is named. A cash expense that leaves it out is refused (#1990)
        r = self.c.post("/api/finance/expenses", headers=self.h,
                        json={"branch_id": self.branch, "category": "rent", "description": description,
                              "amount": amount, "payment_method": method, "shift_id": self.drawer})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def entry_lines(self, expense_id: int) -> dict:
        day = clock.today().isoformat()
        r = self.c.get("/api/ledger/journal", headers=self.h, params={"date_from": day, "date_to": day})
        self.assertEqual(r.status_code, 200, r.text)
        entries = [e for e in r.json()["entries"] if f"Expense #{expense_id}" in e["memo"]]
        self.assertEqual(len(entries), 1, [e["memo"] for e in r.json()["entries"]])
        return {line["account"]: (Decimal(str(line["debit"])), Decimal(str(line["credit"]))) for line in entries[0]["lines"]}

    def test_a_bank_expense_credits_the_bank_and_leaves_the_drawer_alone(self):
        before = self.expected_cash()
        lines = self.entry_lines(self.pay("bank", 250.00, "rent paid by bank"))
        # 6900 is not the account here: rent has its own; what matters is that the bank paid it and the till did not
        self.assertEqual(lines["1010"][1], Decimal("250.00"), "the bank account carries the credit")
        self.assertNotIn("1000", lines, "a bank expense must not touch the cash drawer")
        self.assertEqual(self.expected_cash(), before, "the drawer's expected cash does not move for money paid by bank")

    def test_a_cash_expense_booked_to_a_drawer_comes_out_of_it(self):
        before = self.expected_cash()
        lines = self.entry_lines(self.pay("cash", 50.00, "cash bill"))
        self.assertEqual(lines["1000"][1], Decimal("50.00"))
        self.assertEqual(self.expected_cash(), before - Decimal("50.00"))

    def test_each_path_names_the_methods_it_accepts(self):
        # A sale's refusal names the methods a sale takes. An expense and a payroll run take bank and not credit, so
        # they carry their own code and their own words instead of the sale's, which told the owner their bank
        # transfer was invalid.
        r = self.c.post("/api/finance/expenses", headers=self.h,
                        json={"branch_id": self.branch, "category": "rent", "description": "bad method",
                              "amount": 10, "payment_method": "credit"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "expense_payment_method_invalid")
        r = self.c.post("/api/payroll/run", headers=self.h, json={"month": "2026-11", "payment_method": "credit"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "payroll_payment_method_invalid")
