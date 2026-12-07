"""The finance summary's branches and categories add up to its own expense total (#2075).

An expense of 1,140.00 with 140.00 of VAT inside it costs the business 1,000.00: the 140.00 is input VAT, claimed
back, and the ledger books it to 2100. The P&L printed 1,000.00 while the branches and the categories still summed
the gross 1,140.00 - one response, two figures 140.00 apart, and a pharmacist with no way to tell which one to
believe. Hand arithmetic: 1,140.00 - 140.00 = 1,000.00, and the branch's net profit is its gross profit minus that
1,000.00, never minus 1,140.00.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expbrk_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ExpenseBreakdownNetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _summary(self):
        r = self.c.get("/api/finance/summary?days=30", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _category(self, summary, name):
        return next((row["amount"] for row in summary["expense_categories"] if row["category"] == name), 0.0)

    def test_a_taxed_expense_reaches_the_total_and_the_breakdowns_as_one_figure(self):
        before = self._summary()
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": 1, "category": "utilities", "description": "كهربا",
            "amount": 1140.00, "tax_amount": 140.00, "payment_method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        after = self._summary()
        self.assertAlmostEqual(float(after["pnl"]["operating_expenses"]) - float(before["pnl"]["operating_expenses"]),
                               1000.00, places=2,
                               msg="the VAT is claimed back: the expense costs 1,000.00, not 1,140.00")
        self.assertAlmostEqual(float(self._category(after, "utilities")) - float(self._category(before, "utilities")),
                               1000.00, places=2,
                               msg="the category reports the same 1,000.00 as the total")

    def test_the_branches_and_the_categories_add_up_to_the_total(self):
        """One response may not print three figures for one month's expenses."""
        s = self._summary()
        total = float(s["pnl"]["operating_expenses"])
        by_category = sum(float(row["amount"]) for row in s["expense_categories"])
        by_branch = sum(float(b["expenses"]) for b in s["branches"])
        self.assertAlmostEqual(by_category, total, places=2,
                               msg=f"the categories sum to {by_category:.2f} and the total says {total:.2f}: {s}")
        self.assertAlmostEqual(by_branch, total, places=2,
                               msg=f"the branches sum to {by_branch:.2f} and the total says {total:.2f}: {s}")
        for b in s["branches"]:
            self.assertAlmostEqual(float(b["net_profit"]),
                                   float(b["gross_profit"]) - float(b["expenses"]), places=2,
                                   msg=f"the branch's own row does not add up: {b}")


if __name__ == "__main__":
    unittest.main()
