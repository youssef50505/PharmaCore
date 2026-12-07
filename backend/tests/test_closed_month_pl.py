"""A closed month's profit and loss keeps the figures it was closed with.

The profit and loss is what the accountant files. It used to be rebuilt from the movements on every read, so a row that
reached a closed month later moved the month's profit with nothing on the report saying so. A closed month now reports
the profit it was closed with, and what the movements say today is named in `after_close`.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closed_pl_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ClosedMonthProfitAndLoss(unittest.TestCase):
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
        last_day = clock.today().replace(day=1) - timedelta(days=1)
        cls.month = last_day.strftime("%Y-%m")
        cls.day = last_day.replace(day=10)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def pl(self):
        r = self.c.get(f"/api/reports/profit-loss?month={self.month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:300])
        return r.json()

    def test_a_closed_month_reports_the_profit_it_was_closed_with(self):
        made = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": self.branch_id, "category": "rent", "description": "closed month rent", "amount": 50,
            "payment_method": "bank_transfer", "expense_date": self.day.isoformat()})
        self.assertEqual(made.status_code, 200, made.text[:300])
        closed = self.c.post(f"/api/ledger/periods/{self.month}/close", headers=self.h, json={"note": "filed"})
        self.assertEqual(closed.status_code, 200, closed.text[:300])
        filed = self.pl()
        self.assertAlmostEqual(filed["net_profit"], closed.json()["summary"]["pl"]["net_profit"], places=2)

        # a row that reaches the closed month afterwards: the live profit would now be 25 lower
        db = SessionLocal()
        try:
            db.add(Expense(branch_id=self.branch_id, category="rent", description="late rent", amount=25,
                           payment_method="bank_transfer", expense_date=self.day, recorded_by=self.admin_id))
            db.commit()
        finally:
            db.close()
        after = self.pl()
        self.assertEqual(after["net_profit"], filed["net_profit"], "the filed profit moved")
        self.assertTrue(after.get("closed"), after)
        self.assertEqual(after["after_close"].get("net_profit"), -25.0, after)


if __name__ == "__main__":
    unittest.main()
