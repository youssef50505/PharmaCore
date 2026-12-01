"""The counter-role dashboard is net of refunds: a sale refunded today leaves today's total and count."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_mysales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Sale, StockMovement, User  # noqa: E402
from app.modules.analytics.dashboard_service import my_sales_dashboard  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class MySalesDashboardNetTests(unittest.TestCase):
    def test_refunded_sale_leaves_total_and_count(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            u = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            now = clock.now().replace(hour=10, minute=0, second=0, microsecond=0)

            def sale(n, total, status="completed"):
                s = Sale(invoice_number=f"MS-{n}", branch_id=br.id, cashier_id=u.id, subtotal=total, tax_amount=0,
                         total_amount=total, total_cost=0, status=status, created_at=now)
                db.add(s)
                db.flush()
                return s

            before = my_sales_dashboard(db, u, "week")["kpis"]
            sale(1, 100)
            r = sale(2, 40, status="refunded")
            db.add(StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="refund", quantity_change=1,
                                 reference_type="REFUND", reference_id=r.id, created_at=now))
            db.commit()
            k = my_sales_dashboard(db, u, "week")["kpis"]
            self.assertAlmostEqual(k["total_sales_today"] - before["total_sales_today"], 100.0)
            self.assertEqual(k["transactions_today"] - before["transactions_today"], 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
