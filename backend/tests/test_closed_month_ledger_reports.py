"""A closed month's ledger reports keep the figures they were closed with.

The journal and the trial balance used to rebuild themselves from the movements on every read, so a row that reached a
closed month later - a late record, a code fix that books something differently - changed the month's figures with
nothing on the report saying so. A whole closed month now reports the trial balance it was closed with, and anything
the movements say today is named in `after_close` instead of replacing it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closed_ledger_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ledger.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ClosedMonthLedgerReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def scenario(self, months_back: int):
        """A finished month with one expense in it, closed, then a row that reaches it afterwards.

        Each report test closes its own month, so neither depends on the other having run first."""
        day = clock.today().replace(day=1)
        for _ in range(months_back):
            day = (day - timedelta(days=1)).replace(day=1)
        month = day.strftime("%Y-%m")
        last = (day.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        day = day.replace(day=10)
        made = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch_id, "category": "rent", "description": f"first {month}", "amount": 50,
            "payment_method": "bank_transfer", "expense_date": day.isoformat()})
        self.assertEqual(made.status_code, 200, made.text[:300])
        closed = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "filed"})
        self.assertEqual(closed.status_code, 200, closed.text[:300])
        db = SessionLocal()
        try:  # the service refuses this row; it stands in for any other path that reaches a closed month later
            db.add(Expense(branch_id=self.branch_id, category="rent", description=f"late {month}", amount=25,
                           payment_method="bank_transfer", expense_date=day, recorded_by=self.admin_id))
            db.commit()
        finally:
            db.close()
        return f"date_from={day.replace(day=1).isoformat()}&date_to={last.isoformat()}"

    def get(self, path, query):
        r = self.c.get(f"{path}?{query}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.json()

    def test_the_trial_balance_of_a_closed_month_does_not_move(self):
        after = self.get("/api/ledger/trial-balance", self.scenario(1))
        self.assertEqual(after["total_debit"], 50.0, "the closed month's trial balance moved")
        self.assertTrue(after.get("closed"), after)
        self.assertEqual(after["after_close"].get("total_debit"), 25.0, after)
        self.assertEqual(after["total_debit"], sum(a["debit"] for a in after["accounts"]), after)

    def test_the_journal_of_a_closed_month_names_what_changed_after_it(self):
        journal = self.get("/api/ledger/journal", self.scenario(2))
        self.assertTrue(journal.get("closed"), journal)
        self.assertEqual(journal["after_close"].get("total_debit"), 25.0, journal)
        self.assertTrue(journal.get("entries_are_live"), "the entries are the ledger as it reads today: say so")


if __name__ == "__main__":
    unittest.main()
