"""Owner expenses: edge cases around amounts, text, dates, edit/delete of missing rows, Arabic errors."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expedge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expedge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

BASE = {"branch_id": 1, "category": "rent", "description": "Rent", "amount": 10, "payment_method": "cash",
        "shift_id": None}  # said on purpose: the safe. A cash expense that leaves the key out is refused (#1990)


class ExpenseEdgeCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.ar = {**cls.h, "Accept-Language": "ar"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def count(self):
        db = SessionLocal()
        try:
            return db.query(Expense).count()
        finally:
            db.close()

    def post(self, headers=None, **over):
        return self.c.post("/api/finance/expenses", headers=headers or self.h, json={**BASE, **over})

    def test_rejected_inputs_create_nothing(self):
        before = self.count()
        for over in (
            {"amount": 0}, {"amount": -5}, {"amount": "abc"}, {"amount": "NaN"}, {"amount": 0.004},
            {"description": "   "}, {"description": ""}, {"category": "   "},
            {"expense_date": "31/12/2026"}, {"expense_date": (clock.today() + timedelta(days=5)).isoformat()},
        ):
            r = self.post(**over)
            self.assertIn(r.status_code, (400, 422), f"{over} -> {r.status_code} {r.text}")
        self.assertEqual(self.count(), before)

    def test_sub_cent_amount_is_refused_in_arabic(self):
        r = self.post(self.ar, amount=0.004)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["detail"], "مبلغ المصروف لازم يكون 0.01 جنيه على الأقل.")
        r = self.post(amount=0.004)
        self.assertEqual(r.json()["detail"], "Expense amount must be at least 0.01")

    def test_sub_cent_edit_is_refused_and_row_unchanged(self):
        eid = self.post(amount=25).json()["id"]
        r = self.c.put(f"/api/finance/expenses/{eid}", headers=self.h, json={**BASE, "amount": 0.003})
        self.assertEqual(r.status_code, 400)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(Expense, eid).amount, 25.0)
        finally:
            db.close()

    def test_smallest_and_largest_amounts(self):
        self.assertEqual(self.post(amount=0.01, description="one cent").json()["amount"], 0.01)
        self.assertEqual(self.post(amount=10.005, description="rounds up").json()["amount"], 10.01)
        self.assertEqual(self.post(amount=1e12, description="too big").status_code, 422)

    def test_description_is_trimmed(self):
        r = self.post(description="  مصاريف نظافة  ")
        self.assertEqual(r.status_code, 200)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(Expense, r.json()["id"]).description, "مصاريف نظافة")
        finally:
            db.close()

    def test_missing_expense_edit_and_delete_answer_404_in_arabic(self):
        r = self.c.delete("/api/finance/expenses/999999", headers=self.ar)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "المصروف غير موجود."))
        r = self.c.put("/api/finance/expenses/999999", headers=self.ar, json=BASE)
        self.assertEqual((r.status_code, r.json()["detail"]), (404, "المصروف غير موجود."))

    def test_unknown_values_answer_arabic(self):
        self.assertEqual(self.post(self.ar, category="nonsense").json()["detail"], "بند مصروف غير معروف.")
        # the expense path names the methods an expense accepts, not the sale's set, so its refusal is its own words
        self.assertEqual(self.post(self.ar, payment_method="gold").json()["detail"],
                         "طريقة دفع المصروف لازم تكون كاش أو بنك أو تحويل بنكي أو إنستا باي أو كارت أو محفظة.")
        self.assertEqual(self.post(self.ar, branch_id=99999).json()["detail"], "الفرع غير موجود.")

    def test_summary_period_edge_cases(self):
        r = self.c.get("/api/finance/summary?days=0", headers=self.h)
        self.assertEqual(r.status_code, 422)
        r = self.c.get("/api/finance/summary?date_from=2026-02-01&date_to=2026-01-01", headers=self.h)
        self.assertEqual(r.status_code, 400)
        r = self.c.get("/api/finance/summary?days=7", headers=self.h)
        self.assertEqual(r.status_code, 200)
        self.assertIn("expenses", r.json())


if __name__ == "__main__":
    unittest.main()
