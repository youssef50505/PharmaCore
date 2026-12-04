"""Best sellers must count what customers kept: a partial return on a completed invoice comes off the
quantity, revenue and profit of the best-sellers list (D57)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pm_returns_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, SaleReturn, SaleReturnItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ProductMovementReturnsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SaleReturnItem).delete()
            db.query(SaleReturn).delete()
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            cls.mid = db.query(Medicine).order_by(Medicine.id).first().id
            s = Sale(invoice_number="PMR-1", branch_id=br.id, cashier_id=admin.id, subtotal=300, tax_amount=0,
                     total_amount=300, total_cost=160, status="completed", created_at=clock.now())
            db.add(s)
            db.flush()
            it = SaleItem(sale_id=s.id, medicine_id=cls.mid, medicine_name_en="m", quantity=10, unit="box",
                          unit_price=30, unit_cost=16, line_total=300)
            db.add(it)
            db.flush()
            ret = SaleReturn(sale_id=s.id, branch_id=br.id, user_id=admin.id, refund_amount=270, created_at=clock.now())
            db.add(ret)
            db.flush()
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=it.id, medicine_id=cls.mid, unit="box",
                                  unit_price=30, quantity=9, amount=270))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_partial_return_comes_off_the_best_sellers(self):
        d = self.c.get("/api/reports/product-movement?days=7&limit=10", headers=self.h["admin"]).json()
        row = next(r for r in d["top"] if r["medicine_id"] == self.mid)
        self.assertEqual(row["boxes_sold"], 1)
        self.assertAlmostEqual(row["revenue"], 30.0, places=2)
        self.assertAlmostEqual(row["profit"], 14.0, places=2)


if __name__ == "__main__":
    unittest.main()
