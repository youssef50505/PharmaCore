"""Finance page API contract: what the Finance page (الإدارة المالية) relies on.

Covers the page's direct routes - GET /api/finance/summary, GET/POST /api/finance/expenses,
PUT/DELETE /api/finance/expenses/{id}:

* route validation (days bounds, malformed dates, the 731-day cap, money field bounds);
* piaster-exact money at the JSON edge (0.004 refused, 0.005 -> 0.01, 3 x 0.01 sums to 0.03);
* the summary's newest-100 page cap vs. the full list endpoint the CSV export uses;
* the double-submit dedupe returning the first row;
* supplier_payment rows hidden from the page and refused on edit/delete;
* inactive-branch rules (no new expenses there, in-place edits still allowed);
* the expense_date future boundary (tomorrow allowed, the day after refused);
* Arabic descriptions stored byte-identical, Arabic-Indic digits preserved, trimming;
* the finance capability gate on all five routes.

Conventions pinned here (owner rules): Decimal inside, floats only at the JSON edge,
`date_range_too_long` for over-long periods, `require_capability("finance")` on every route.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finpage_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'finpage.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class FinancePageApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Expense).delete()
            db.commit()
            cls.main_branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            cls.other_branch = db.query(Branch).filter(Branch.id != cls.main_branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        cls.h_staff = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # ---- helpers
    def post(self, headers=None, **over):
        body = {"branch_id": self.main_branch, "category": "utilities", "description": "مصروف اختبار",
                "amount": 25, "payment_method": "bank_transfer"}
        body.update(over)
        return self.c.post("/api/finance/expenses", json=body, headers=headers or self.h)

    def summary(self, qs=""):
        r = self.c.get("/api/finance/summary" + qs, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def expense_row(self, eid):
        for e in self.summary("?days=365")["expenses"]:
            if e["id"] == eid:
                return e
        return None

    # ---- route validation
    def test_days_bounds_and_malformed_dates(self):
        for url in ("/api/finance/summary?days=0", "/api/finance/summary?days=366", "/api/finance/summary?days=abc",
                    "/api/finance/expenses?days=0", "/api/finance/expenses?days=366",
                    "/api/finance/summary?date_from=not-a-date", "/api/finance/expenses?date_to=2026-13-01"):
            r = self.c.get(url, headers=self.h)
            self.assertEqual(r.status_code, 422, f"{url}: {r.text}")

    def test_period_longer_than_two_years_refused_with_registered_code(self):
        today = clock.today()
        r = self.c.get(f"/api/finance/summary?date_from={today - timedelta(days=800)}&date_to={today}", headers=self.h)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "date_range_too_long")

    def test_amount_field_bounds(self):
        self.assertEqual(self.post(amount=0).status_code, 422)
        self.assertEqual(self.post(amount=-5).status_code, 422)
        self.assertEqual(self.post(amount=100_000_001).status_code, 422)
        # NaN/Infinity cannot be built by the json= encoder; send the literal a broken client would
        raw = '{"branch_id": %d, "category": "utilities", "description": "x", "amount": NaN, "payment_method": "cash"}' % self.main_branch
        r = self.c.post("/api/finance/expenses", content=raw, headers={**self.h, "Content-Type": "application/json"})
        self.assertEqual(r.status_code, 422, r.text)

    # ---- piaster-exact money
    def test_sub_piaster_amount_refused_half_piaster_rounds_up(self):
        r = self.post(amount=0.004)  # passes "gt 0" but stores as 0.00: a zero row that looks real
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "amount_too_small")
        r = self.post(amount=0.005)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["amount"], 0.01)

    def test_rounding_half_up_at_the_json_edge(self):
        r = self.post(amount=10.005, description="تقريب نصف قرش")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.expense_row(r.json()["id"])["amount"], 10.01)

    def test_piaster_sum_stays_exact(self):
        before = self.summary()["pnl"]["operating_expenses"]
        ids = [self.post(amount=0.01, description=f"قرش {i}").json()["id"] for i in range(3)]
        after = self.summary()["pnl"]["operating_expenses"]
        self.assertEqual(round(after - before, 2), 0.03)  # never 0.030000000000000004
        for eid in ids:
            self.assertEqual(self.expense_row(eid)["amount"], 0.01)

    # ---- the newest-100 page cap and the full list behind the CSV export
    def test_summary_caps_expenses_at_100_list_returns_all(self):
        before_count = self.summary("?days=365")["expenses_count"]
        db = SessionLocal()
        try:
            today = clock.today()
            db.add_all([Expense(branch_id=self.main_branch, category="other", description=f"bulk-{i}",
                                amount=1.0, payment_method="cash", expense_date=today) for i in range(105)])
            db.commit()
        finally:
            db.close()
        s = self.summary("?days=365")
        self.assertEqual(s["expenses_count"], before_count + 105)
        self.assertEqual(len(s["expenses"]), 100)  # the page shows the newest 100
        r = self.c.get("/api/finance/expenses?days=365", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["count"], before_count + 105)
        self.assertEqual(len(r.json()["expenses"]), before_count + 105)  # the CSV export gets them all

    # ---- double-submit dedupe
    def test_double_submit_returns_the_first_expense(self):
        body = {"branch_id": self.main_branch, "category": "maintenance", "description": "دبل كليك اختبار فريد",
                "amount": 77.5, "payment_method": "bank_transfer"}
        r1 = self.c.post("/api/finance/expenses", json=body, headers=self.h)
        r2 = self.c.post("/api/finance/expenses", json=body, headers=self.h)
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r1.json()["id"], r2.json()["id"])
        rows = [e for e in self.summary("?days=365")["expenses"] if e["description"] == "دبل كليك اختبار فريد"]
        self.assertEqual(len(rows), 1)

    # ---- supplier_payment rows are ledger-owned, not page expenses
    def test_supplier_payment_category_hidden_and_readonly(self):
        db = SessionLocal()
        try:
            row = Expense(branch_id=self.main_branch, category="supplier_payment", description="قيد مورد آلي",
                          amount=500.0, payment_method="cash", expense_date=clock.today())
            db.add(row)
            db.commit()
            sp_id = row.id
        finally:
            db.close()
        s = self.summary("?days=365")
        self.assertNotIn(sp_id, [e["id"] for e in s["expenses"]])
        listed = self.c.get("/api/finance/expenses?days=365", headers=self.h).json()
        self.assertNotIn(sp_id, [e["id"] for e in listed["expenses"]])
        body = {"branch_id": self.main_branch, "category": "other", "description": "x", "amount": 1, "payment_method": "cash"}
        self.assertEqual(self.c.put(f"/api/finance/expenses/{sp_id}", json=body, headers=self.h).status_code, 404)
        self.assertEqual(self.c.delete(f"/api/finance/expenses/{sp_id}", headers=self.h).status_code, 404)

    # ---- inactive branch rules
    def test_inactive_branch_blocks_new_expenses_but_not_inplace_edits(self):
        r = self.post(branch_id=self.other_branch, description="فرع قبل الوقف")
        self.assertEqual(r.status_code, 200, r.text)
        eid = r.json()["id"]
        db = SessionLocal()
        try:
            db.query(Branch).filter(Branch.id == self.other_branch).update({"is_active": False})
            db.commit()
        finally:
            db.close()
        try:
            r = self.post(branch_id=self.other_branch, description="فرع بعد الوقف")
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "branch_inactive")
            # editing the branch's own old expense stays allowed
            body = {"branch_id": self.other_branch, "category": "rent", "description": "تعديل في نفس الفرع",
                    "amount": 30, "payment_method": "bank_transfer"}
            r = self.c.put(f"/api/finance/expenses/{eid}", json=body, headers=self.h)
            self.assertEqual(r.status_code, 200, r.text)
            # but an expense cannot be moved onto a deactivated branch
            r2 = self.post(description="مصروف فرع رئيسي")
            eid2 = r2.json()["id"]
            r = self.c.put(f"/api/finance/expenses/{eid2}", json={**body, "branch_id": self.other_branch}, headers=self.h)
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "branch_inactive")
        finally:
            db = SessionLocal()
            try:
                db.query(Branch).filter(Branch.id == self.other_branch).update({"is_active": True})
                db.commit()
            finally:
                db.close()

    # ---- expense_date future boundary
    def test_expense_date_tomorrow_allowed_day_after_refused(self):
        today = clock.today()
        r = self.post(expense_date=(today + timedelta(days=1)).isoformat(), description="مصروف الغد")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.post(expense_date=(today + timedelta(days=2)).isoformat(), description="مصروف بعد الغد")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "expense_date_future")

    # ---- Arabic text and digits
    def test_arabic_description_trimmed_and_preserved_byte_identical(self):
        raw = "  كهرباء شهر ١١ - فاتورة ٤٥٠٫٥ جنيه  "
        r = self.post(description=raw)
        self.assertEqual(r.status_code, 200, r.text)
        row = self.expense_row(r.json()["id"])
        self.assertEqual(row["description"], raw.strip())  # Arabic-Indic digits survive untouched
        r = self.post(description="   ")
        self.assertEqual(r.status_code, 422, r.text)
        r = self.post(description="س" * 256)
        self.assertEqual(r.status_code, 422, r.text)

    def test_category_trimmed_before_matching(self):
        r = self.post(category="  rent  ")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.expense_row(r.json()["id"])["category"], "rent")

    # ---- capability gate on every route the page calls
    def test_finance_capability_required_on_all_five_routes(self):
        r = self.post(description="مصروف بوابة الصلاحية")
        eid = r.json()["id"]
        body = {"branch_id": self.main_branch, "category": "rent", "description": "x", "amount": 1,
                "payment_method": "bank_transfer"}
        checks = [
            self.c.get("/api/finance/summary", headers=self.h_staff),
            self.c.get("/api/finance/expenses", headers=self.h_staff),
            self.c.post("/api/finance/expenses", json=body, headers=self.h_staff),
            self.c.put(f"/api/finance/expenses/{eid}", json=body, headers=self.h_staff),
            self.c.delete(f"/api/finance/expenses/{eid}", headers=self.h_staff),
        ]
        for r in checks:
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(r.json()["code"], "permission_required")

    # ---- unknown ids
    def test_unknown_expense_edit_delete_404(self):
        body = {"branch_id": self.main_branch, "category": "rent", "description": "x", "amount": 1,
                "payment_method": "bank_transfer"}
        self.assertEqual(self.c.put("/api/finance/expenses/999999", json=body, headers=self.h).status_code, 404)
        self.assertEqual(self.c.delete("/api/finance/expenses/999999", headers=self.h).status_code, 404)


if __name__ == "__main__":
    unittest.main()
