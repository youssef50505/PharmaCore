"""Owner KPI (GET /api/kpi/owner): the query count must not grow with the number of invoices or cashiers. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_kpiperf_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'kp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, SaleItem, SalePayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _add_sales(db, user, med, start, n, method):
    for k in range(start, start + n):
        s = Sale(invoice_number=f"KP-{k:04d}", branch_id=user.branch_id, cashier_id=user.id, subtotal=100, total_amount=100,
                 amount_paid=100, payment_method=method, status="completed", created_at=clock.now())
        db.add(s)
        db.flush()
        db.add(SaleItem(sale_id=s.id, medicine_id=med.id, medicine_name_en="M", medicine_name_ar="د", quantity=1,
                        unit_price=100, unit_cost=1, line_total=100, unit="box"))
        db.add(SalePayment(sale_id=s.id, method=method, amount=100))
    db.commit()


class KpiOwnerPerfTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.db = SessionLocal()
        seed_database(cls.db)
        cls.user = cls.db.query(User).filter(User.username == "admin").first()
        cls.med = cls.db.query(Medicine).order_by(Medicine.id).first()
        cls.db.query(SaleItem).delete()
        cls.db.query(SalePayment).delete()
        cls.db.query(Sale).delete()
        cls.db.commit()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        cls.db.close()
        engine.dispose()

    def _count(self):
        n = {"v": 0}

        def cnt(*a, **k):
            n["v"] += 1
        event.listen(engine, "before_cursor_execute", cnt)
        try:
            r = self.c.get("/api/kpi/owner", headers=self.h)
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        return r, n["v"]

    def test_TC_KPI_PERF_01_query_count_is_flat_and_numbers_add_up(self):
        _add_sales(self.db, self.user, self.med, 0, 3, "cash")
        r1, c1 = self._count()
        _add_sales(self.db, self.user, self.med, 3, 40, "card")
        r2, c2 = self._count()
        self.assertEqual((r1.status_code, r2.status_code), (200, 200))
        self.assertEqual(r1.json()["today"]["invoices"], 3)
        self.assertEqual(r2.json()["today"]["invoices"], 43)
        self.assertEqual(r2.json()["today"]["revenue"], 4300.0)
        self.assertEqual(r2.json()["payment_split"]["card"], 4000.0)
        self.assertEqual(c1, c2, f"KPI queries grew with invoices: {c1} vs {c2}")
        self.assertLessEqual(c2, 45, f"KPI used {c2} queries")


if __name__ == "__main__":
    unittest.main()
