"""Finance page: the summary and the expense list run a flat number of queries however many expenses there are
(each row used to lazy-load its branch name: one extra query per expense). Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

N = 150


class FinanceExpensesPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            u = db.query(User).filter(User.username == "admin").first()
            branches = []
            for i in range(5):
                b = Branch(name_en=f"PerfBranch {i}", name_ar=f"فرع {i}", code=f"PB{i}", is_active=True)
                db.add(b)
                db.flush()
                branches.append(b.id)
            for i in range(N):
                db.add(Expense(branch_id=branches[i % 5], category="rent", description=f"e{i}", amount=10 + i,
                               payment_method="bank_transfer", expense_date=clock.today(), recorded_by=u.id))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _count(self, url):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(url, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), n["v"]

    def test_expense_list_query_count_is_flat(self):
        body, n = self._count("/api/finance/expenses?days=30")
        self.assertGreaterEqual(body["count"], N)
        self.assertEqual(sum(1 for e in body["expenses"] if e["branch_name_en"].startswith("PerfBranch")), N)
        self.assertLessEqual(n, 9, n)

    def test_summary_query_count_is_flat(self):
        body, n = self._count("/api/finance/summary?days=30")
        self.assertGreaterEqual(body["expenses_count"], N)
        self.assertEqual(len(body["expenses"]), 100 if body["expenses_count"] >= 100 else body["expenses_count"])
        self.assertLessEqual(n, 25, n)

    def test_summary_builds_entities_only_for_the_page(self):
        loaded = {"n": 0}

        def on_load(*a, **k):
            loaded["n"] += 1
        event.listen(Expense, "load", on_load)
        try:
            body, _ = self._count("/api/finance/summary?days=30")
        finally:
            event.remove(Expense, "load", on_load)
        self.assertGreater(body["expenses_count"], 100)
        self.assertLessEqual(loaded["n"], 100, loaded["n"])  # totals come from three columns, not one object per expense


if __name__ == "__main__":
    unittest.main()
