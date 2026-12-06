"""Every list answers the same page shape: the rows, the whole match count in X-Total-Count, and an offset that skips.

The CRUD matrix audit found four lists that disagreed with the rest: customers and users answered a bare array
with no total, returns took a limit but no offset, and expenses answered a count but took neither a limit nor an
offset. A screen cannot page what it cannot count, and four answers mean four client code paths for one job. All
four now answer the shape medicines, sales, purchases and suppliers already use: the page as an array, the total
of every match in X-Total-Count, and offset/limit that skip and cut.

The tests below take a page of one, then the next page of one, and require that they are different rows and that
the header is the whole count rather than the size of the page. Expenses also keeps its `count` field, which now
carries the whole count too, and a request with no limit still returns the whole period, because the CSV export
needs every row.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_paging_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'paging.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ListPagingShapeTests(unittest.TestCase):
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
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False).first().id  # noqa: E712
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def total(self, response):
        self.assertIn("x-total-count", {k.lower() for k in response.headers}, "the list must carry X-Total-Count")
        return int(response.headers["X-Total-Count"])

    def make_sale(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1,
            "items": [{"medicine_id": self.med_id, "quantity": 2}],
            "payment_method": "cash",
            "amount_paid": 100000,
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def make_return(self):
        sale = self.make_sale()
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def make_expense(self, description):
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": 1, "category": "other", "description": description, "amount": 25.0,
            "payment_method": "card",
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    # --- customers ---------------------------------------------------------
    def test_customers_carry_the_whole_count_and_an_offset(self):
        whole = self.c.get("/api/customers", headers=self.h).json()
        self.assertGreaterEqual(len(whole), 2, "the seed needs at least two customers for this test")
        first = self.c.get("/api/customers", headers=self.h, params={"limit": 1, "offset": 0})
        second = self.c.get("/api/customers", headers=self.h, params={"limit": 1, "offset": 1})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(len(first.json()), 1, "limit must cut the page")
        self.assertEqual(self.total(first), len(whole), "the header is every match, not the page")
        self.assertEqual(self.total(second), len(whole))
        self.assertNotEqual(first.json()[0]["id"], second.json()[0]["id"], "offset must skip")

    # --- employees ---------------------------------------------------------
    def test_employees_carry_the_whole_count_and_an_offset(self):
        whole = self.c.get("/api/users", headers=self.h).json()
        self.assertGreaterEqual(len(whole), 2)
        first = self.c.get("/api/users", headers=self.h, params={"limit": 1, "offset": 0})
        second = self.c.get("/api/users", headers=self.h, params={"limit": 1, "offset": 1})
        self.assertEqual(len(first.json()), 1)
        self.assertEqual(self.total(first), len(whole))
        self.assertNotEqual(first.json()[0]["id"], second.json()[0]["id"])

    # --- returns -----------------------------------------------------------
    def test_returns_take_an_offset_and_carry_the_whole_count(self):
        self.make_return()
        self.make_return()
        whole = self.c.get("/api/returns", headers=self.h).json()
        self.assertGreaterEqual(len(whole), 2, "two returns were just made")
        first = self.c.get("/api/returns", headers=self.h, params={"limit": 1, "offset": 0})
        second = self.c.get("/api/returns", headers=self.h, params={"limit": 1, "offset": 1})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(len(first.json()), 1)
        self.assertEqual(self.total(first), len(whole))
        self.assertNotEqual(first.json()[0]["id"], second.json()[0]["id"], "offset must skip the newest return")

    # --- expenses ----------------------------------------------------------
    def test_expenses_take_a_limit_and_an_offset_and_still_count_the_whole_period(self):
        for i in range(3):
            self.make_expense(f"paging test expense {i}")
        whole = self.c.get("/api/finance/expenses", headers=self.h).json()
        self.assertGreaterEqual(whole["count"], 3)
        self.assertEqual(len(whole["expenses"]), whole["count"], "no limit still returns the whole period")

        seen = []
        for offset in range(3):
            page = self.c.get("/api/finance/expenses", headers=self.h, params={"limit": 1, "offset": offset})
            self.assertEqual(page.status_code, 200, page.text)
            body = page.json()
            self.assertEqual(len(body["expenses"]), 1, "limit must cut the page")
            self.assertEqual(body["count"], whole["count"], "count is the whole period, not the page")
            self.assertEqual(self.total(page), whole["count"])
            seen.append(body["expenses"][0]["id"])
        self.assertEqual(len(set(seen)), 3, "each offset must return a different expense")

    def test_a_page_of_expenses_is_stable_between_two_identical_requests(self):
        self.make_expense("paging stability expense")
        one = self.c.get("/api/finance/expenses", headers=self.h, params={"limit": 2, "offset": 0}).json()
        two = self.c.get("/api/finance/expenses", headers=self.h, params={"limit": 2, "offset": 0}).json()
        self.assertEqual([e["id"] for e in one["expenses"]], [e["id"] for e in two["expenses"]])


if __name__ == "__main__":
    unittest.main()
