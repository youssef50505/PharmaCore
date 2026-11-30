"""POS history (GET /api/sales): the query count must not grow with the number of invoices on the page. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, SalePayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

N = 30


class PosHistoryPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            u = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            db.query(SaleItem).delete()
            db.query(SalePayment).delete()
            db.query(Sale).delete()
            for k in range(N):
                s = Sale(invoice_number=f"PH-{k:03d}", branch_id=u.branch_id, cashier_id=u.id, subtotal=100, total_amount=100,
                         amount_paid=100, payment_method="cash", status="completed")
                db.add(s)
                db.flush()
                for j in range(2):
                    db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en="M", medicine_name_ar="د", quantity=1,
                                    unit_price=50, unit_cost=1, line_total=50, unit="box"))
                db.add(SalePayment(sale_id=s.id, method="cash", amount=100))
            db.commit()
            cls.branch_id = u.branch_id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _count(self, path):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get(path, headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        return r, n["v"]

    def test_TC_POS_PERF_01_history_query_count_is_flat(self):
        r1, c1 = self._count("/api/sales?limit=2")
        r2, c2 = self._count(f"/api/sales?limit={N}")
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual((len(r1.json()), len(r2.json())), (2, N))
        self.assertEqual(c1, c2, f"history queries grew with the page: {c1} vs {c2}")

    def test_TC_POS_PERF_02_history_rows_still_complete(self):
        rows = self.c.get(f"/api/sales?limit={N}", headers=self.h).json()
        for s in rows:
            self.assertEqual(len(s["items"]), 2)
            self.assertEqual([p["method"] for p in s["payments"]], ["cash"])
            self.assertEqual(s["items"][0]["returned_quantity"], 0)
            self.assertIsNone(s["insurance"])


if __name__ == "__main__":
    unittest.main()


class PosCheckoutQueryBudget(unittest.TestCase):
    """TC-POS-PERF-03: a checkout reads each medicine once, so ten lines stay under a fixed per-line budget."""

    def test_TC_POS_PERF_03_checkout_per_line_queries(self):
        c = TestClient(app)
        h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}
        db = SessionLocal()
        try:
            br = db.query(User).filter(User.username == "admin").first().branch_id
            ids = [m.id for m in db.query(Medicine).filter(Medicine.is_active == True).limit(8).all()]  # noqa: E712
        finally:
            db.close()
        c.post("/api/shifts/open", headers=h, json={"opening_cash": 500})
        counts = []
        for n in (1, 8):
            k = {"v": 0}

            def cnt(*a, **kw):
                k["v"] += 1
            event.listen(engine, "before_cursor_execute", cnt)
            try:
                r = c.post("/api/sales", headers=h, json={"branch_id": br, "payment_method": "cash", "amount_paid": 100000,
                                                          "items": [{"medicine_id": i, "quantity": 1} for i in ids[:n]]})
            finally:
                event.remove(engine, "before_cursor_execute", cnt)
            self.assertEqual(r.status_code, 200, r.text)
            counts.append(k["v"])
        self.assertLessEqual((counts[1] - counts[0]) / 7, 8, counts)
