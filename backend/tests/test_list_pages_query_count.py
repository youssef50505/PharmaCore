"""Query-count guards for the three big list pages - Medicines, Inventory overview, Stock ledger.
Each must answer in a CONSTANT number of SQL statements however large the data grows (no N+1):
the count is measured, then measured again after doubling the data, and must not move. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_listq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lq.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale, SaleItem  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


def _grow(db, tag, n, br):
    today = clock.today()
    for i in range(n):
        m = Medicine(name_en=f"{tag}Med{i}", name_ar=f"د{tag}{i}", barcode=f"{tag}{i:06d}", category="X",
                     purchase_price=2, selling_price=3, min_stock=1, strips_per_box=2, tablets_per_strip=5,
                     is_active=True)
        db.add(m)
        db.flush()
        for b in range(2):
            db.add(MedicineBatch(medicine_id=m.id, branch_id=br, batch_number=f"{tag}{i}-{b}",
                                 expiry_date=today + timedelta(days=100 + b), quantity=3 + b, loose_units=4,
                                 initial_quantity=3 + b, purchase_price=2.5, status="active"))
    db.commit()


class ListPagesQueryCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.br = db.query(Branch).order_by(Branch.id).first().id
            _grow(db, "A", 60, cls.br)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _get(self, path):
        n = [0]

        def count(*_a):
            n[0] += 1

        event.listen(engine, "before_cursor_execute", count)
        try:
            r = self.c.get(path, headers=self.h["admin"])
        finally:
            event.remove(engine, "before_cursor_execute", count)
        self.assertEqual(r.status_code, 200, f"{path}: {r.text[:300]}")
        return n[0]

    def _assert_constant(self, path, budget):
        first = self._get(path)          # warms any caches
        type(self).grown = getattr(type(self), "grown", 0) + 1
        db = SessionLocal()
        try:
            _grow(db, f"G{type(self).grown}", 60, self.br)  # double the data
        finally:
            db.close()
        again = self._get(path)
        self.assertEqual(again, first, f"{path}: query count grew with the data ({first} -> {again})")
        self.assertLessEqual(first, budget, f"{path}: {first} queries, budget {budget}")

    def test_medicines_list_constant(self):
        self._assert_constant("/api/medicines?limit=50", 8)

    def test_inventory_overview_constant(self):
        self._assert_constant("/api/inventory/overview", 15)

    def test_stock_ledger_constant(self):
        self._assert_constant("/api/inventory/stock-ledger?limit=50", 12)


if __name__ == "__main__":
    unittest.main()
