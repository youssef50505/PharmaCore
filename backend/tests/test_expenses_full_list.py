"""The Finance page shows the newest 100 expenses; the summary says how many there are and GET /api/finance/expenses
returns all of them (the CSV export uses it, so it is no longer cut at 100)."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_explist_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'e.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpensesFullListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Expense).delete()
            br = db.query(Branch).order_by(Branch.id).first()
            for i in range(130):
                db.add(Expense(branch_id=br.id, category="other", description=f"e{i}", amount=10, payment_method="cash",
                               expense_date=date(2019, 3, 1 + i % 28)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_summary_is_capped_but_reports_the_count(self):
        d = self.c.get("/api/finance/summary?date_from=2019-03-01&date_to=2019-03-31", headers=self.h).json()
        self.assertEqual(len(d["expenses"]), 100)
        self.assertEqual(d["expenses_count"], 130)

    def test_full_list_has_every_expense_and_respects_the_period(self):
        d = self.c.get("/api/finance/expenses?date_from=2019-03-01&date_to=2019-03-31", headers=self.h).json()
        self.assertEqual(d["count"], 130)
        self.assertEqual(len(d["expenses"]), 130)
        self.assertEqual(sum(e["amount"] for e in d["expenses"]), 1300)
        d2 = self.c.get("/api/finance/expenses?date_from=2019-03-01&date_to=2019-03-01", headers=self.h).json()
        self.assertTrue(0 < d2["count"] < 130)

    def test_full_list_needs_the_finance_capability(self):
        r = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.assertEqual(self.c.get("/api/finance/expenses", headers=h).status_code, 403)


if __name__ == "__main__":
    unittest.main()
