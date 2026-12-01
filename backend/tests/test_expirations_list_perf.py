"""Expirations list: constant query count, counts cover the whole filtered set even when the page is small. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_explist_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'el.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpirationsListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(MedicineBatch).update({"quantity": 0})  # seeded stock is out of the list (quantity 0)
            br = db.query(Branch).order_by(Branch.id).first().id
            today = clock.today()
            cls.days = [-10, -1, 0, 5, 30, 31, 90, 91, 400]
            for i, d in enumerate(cls.days):
                m = Medicine(name_en=f"ExpM{i}", name_ar=f"د{i}", barcode=f"EXP{i:05d}", category="X", purchase_price=2,
                             selling_price=3, min_stock=1, strips_per_box=1, tablets_per_strip=1, is_active=True)
                db.add(m)
                db.flush()
                db.add(MedicineBatch(medicine_id=m.id, branch_id=br, batch_number=f"E{i}", expiry_date=today + timedelta(days=d),
                                     quantity=3, initial_quantity=3, purchase_price=2.5, status="active"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _get(self, qs=""):
        n = [0]

        def count(*_a):
            n[0] += 1

        event.listen(engine, "before_cursor_execute", count)
        try:
            r = self.c.get("/api/expirations" + qs, headers=self.h["admin"])
        finally:
            event.remove(engine, "before_cursor_execute", count)
        self.assertEqual(r.status_code, 200, r.text)
        return r, n[0]

    def test_buckets_boundaries(self):
        r, _ = self._get()
        b = r.json()["buckets"]
        self.assertEqual(sorted(x["days_left"] for x in b["expired"]), [-10, -1, 0])
        self.assertEqual(sorted(x["days_left"] for x in b["critical_30"]), [5, 30])
        self.assertEqual(sorted(x["days_left"] for x in b["warning_90"]), [31, 90])
        self.assertEqual(sorted(x["days_left"] for x in b["safe"]), [91, 400])
        self.assertEqual(r.json()["counts"]["expired_value"], 22.5)  # 3 batches x 3 units x 2.50
        self.assertEqual(r.json()["counts"]["near_expiry_value"], 30.0)

    def test_counts_cover_whole_set_when_paged(self):
        full, _ = self._get()
        page, _ = self._get("?limit=2")
        self.assertEqual(page.json()["counts"], full.json()["counts"])
        self.assertEqual(page.headers["x-total-count"], str(len(self.days)))
        self.assertEqual(sum(len(v) for v in page.json()["buckets"].values()), 2)
        later, _ = self._get("?limit=2&offset=7")
        self.assertEqual(sorted(x["days_left"] for x in later.json()["buckets"]["safe"]), [91, 400])

    def test_query_count_does_not_grow_with_rows(self):
        _, n = self._get()
        # 7 constant queries: the summary is one SQL counts pass plus one small read of only the
        # expired/critical/warning rows (for the money totals) - it used to be one scan that loaded
        # EVERY batch row into Python, which is what paged the endpoint's time with inventory size
        self.assertLessEqual(n, 7)

    def test_days_filter(self):
        r, _ = self._get("?days=30")
        self.assertEqual(r.headers["x-total-count"], "5")
        self.assertEqual(r.json()["counts"]["safe"], 0)


if __name__ == "__main__":
    unittest.main()
