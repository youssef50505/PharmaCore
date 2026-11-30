"""Latency gate at ~50k sales: the hot read paths must stay indexed and aggregated in SQL.

Runs against a private database so the shared one-process suite never sees the bulk rows.
Budgets are generous (CI runners vary); the point is to catch O(n^2) scans and N+1 regressions,
not to micro-benchmark.
"""
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_latency_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lat.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.core.database import Base  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.pos.sales_service import list_sales  # noqa: E402
from app.modules.analytics.dashboard_service import sales_chart  # noqa: E402

SALES = 50_000
PAGE_BUDGET_S = 3.0
CHART_BUDGET_S = 5.0


def _seed(db):
    branch = Branch(name_en="Main", name_ar="رئيسي", code="MAIN", is_active=True)
    user = User(username="cashier", password_hash="x", full_name_en="Cash", full_name_ar="كاش",
                role="assistant", is_active=True)
    med = Medicine(name_en="Med", name_ar="دواء", barcode="6000001")
    db.add_all([branch, user, med])
    db.commit()
    t0 = datetime(2026, 1, 1, 8, 0, 0)
    for chunk in range(0, SALES, 5000):
        db.execute(Sale.__table__.insert(), [
            dict(invoice_number=f"INV-{i:07d}", branch_id=branch.id, cashier_id=user.id,
                 subtotal=100.0, discount_amount=0.0, tax_amount=14.0, total_amount=114.0,
                 total_cost=70.0, amount_paid=114.0, payment_method="cash", status="completed",
                 created_at=t0 + timedelta(minutes=i % 60_000))
            for i in range(chunk, chunk + 5000)
        ])
        db.execute(SaleItem.__table__.insert(), [
            dict(sale_id=i + 1, medicine_id=med.id, medicine_name_en="Med", quantity=2, unit="box",
                 unit_price=50.0, unit_cost=35.0, discount_amount=0.0, line_total=100.0)
            for i in range(chunk, chunk + 5000)
        ])
        db.commit()
    return branch, user


class LatencyGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = create_engine(f"sqlite:///{(TMP / 'lat.db').as_posix()}")
        Base.metadata.create_all(engine)
        cls.db = sessionmaker(bind=engine)()
        cls.branch, cls.user = _seed(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def test_sales_list_count_and_page(self):
        response = SimpleNamespace(headers={})
        start = time.perf_counter()
        rows = list_sales(response, self.branch.id, "completed", 50, 0, self.db, self.user)
        elapsed = time.perf_counter() - start
        self.assertEqual(response.headers["X-Total-Count"], str(SALES))
        self.assertEqual(len(rows), 50)
        self.assertLess(elapsed, PAGE_BUDGET_S, f"sales list took {elapsed:.2f}s over {SALES} rows")

    def test_dashboard_chart_aggregation(self):
        sales_q = self.db.query(Sale)
        start = time.perf_counter()
        buckets = sales_chart(sales_q, datetime(2026, 3, 1).date(), "month", db=None)
        elapsed = time.perf_counter() - start
        self.assertTrue(buckets)
        self.assertLess(elapsed, CHART_BUDGET_S, f"sales chart took {elapsed:.2f}s over {SALES} rows")


if __name__ == "__main__":
    unittest.main()
