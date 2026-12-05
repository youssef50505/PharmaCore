"""The supplier list must not be able to return an unbounded number of rows.

A pharmacy grows its supplier list forever, and the list endpoint returned every row with a per-row PO
roll-up: fine at 20 suppliers, hundreds of kilobytes at 1,000. It now takes a page (limit/offset) and a
search term, reports how many rows match in X-Total-Count, and never returns more than MAX_LIMIT rows
even when a caller asks for more.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_suplist_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'suplist.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, insert  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Supplier  # noqa: E402
from app.modules.purchasing.suppliers_service import DEFAULT_LIMIT, MAX_LIMIT  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SEEDED = 400


class SuppliersListCapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.execute(insert(Supplier), [
                # every third supplier owes money, so the summary has something to count over the whole book
                dict(name_en=f"Vendor {i:04d}", name_ar=f"مورد {i:04d}", phone=f"010000{i:04d}", email="",
                     address="", tax_id="", payment_terms="30 days", balance_due=(500.0 if i % 3 == 0 else 0.0),
                     is_active=True)
                for i in range(SEEDED)
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get_page(self, path):
        calls = {"n": 0}

        def cnt(*a, **k):
            calls["n"] += 1

        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(path, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        return r, calls["n"]

    def get(self, qs=""):
        calls = {"n": 0}

        def cnt(*a, **k):
            calls["n"] += 1

        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(f"/api/suppliers{qs}", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual(r.status_code, 200, r.text)
        return r, calls["n"]

    def total(self, r):
        return int(r.headers["X-Total-Count"])

    def test_default_page_is_capped_and_reports_the_full_count(self):
        r, queries = self.get()
        self.assertEqual(len(r.json()), DEFAULT_LIMIT)
        self.assertGreaterEqual(self.total(r), SEEDED)
        self.assertLessEqual(queries, 8, f"{queries} queries for one capped supplier page")

    def test_asking_for_more_than_the_max_is_capped_not_rejected(self):
        r, _ = self.get(f"?limit={MAX_LIMIT * 10}")
        self.assertEqual(len(r.json()), min(self.total(r), MAX_LIMIT))
        self.assertGreaterEqual(self.total(r), SEEDED)

    def test_offset_walks_the_list_without_repeating_a_supplier(self):
        first, _ = self.get("?limit=100&offset=0")
        second, _ = self.get("?limit=100&offset=100")
        ids = [s["id"] for s in first.json()] + [s["id"] for s in second.json()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(self.total(first), self.total(second))

    def test_payables_summary_counts_the_whole_book_not_one_page(self):
        owing = [i for i in range(SEEDED) if i % 3 == 0]
        r, queries = self.get_page("/api/suppliers/payables-summary")
        body = r.json()
        self.assertGreaterEqual(body["suppliers_with_balance"], len(owing))
        self.assertGreater(body["total_outstanding"], 500.0 * len(owing) - 1)
        self.assertLessEqual(queries, 5, f"{queries} queries for the payables summary")

    def test_search_matches_arabic_and_english_names(self):
        r, _ = self.get("?q=مورد 0042")
        names = [s["name_ar"] for s in r.json()]
        self.assertIn("مورد 0042", names)
        self.assertEqual(self.total(r), 1)
        r2, _ = self.get("?q=Vendor 0007")
        self.assertEqual([s["name_en"] for s in r2.json()], ["Vendor 0007"])


if __name__ == "__main__":
    unittest.main()
