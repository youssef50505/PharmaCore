"""Dashboard best sellers: the period of the chart, net of refunds, tablets and boxes not added together."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_bs2_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DashboardBestSellersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            a, b, old = db.query(Medicine).order_by(Medicine.id).limit(3).all()
            a.strips_per_box, a.tablets_per_strip = 2, 10  # 20 tablets in a box
            b.strips_per_box, b.tablets_per_strip = 1, 1
            noon = clock.now().replace(hour=12, minute=0, second=0, microsecond=0)
            cls.a_id, cls.b_id, cls.old_id = a.id, b.id, old.id

            def sale(n, when, items):
                s = Sale(invoice_number=f"BS-{n}", branch_id=br.id, cashier_id=admin.id, subtotal=0, tax_amount=0,
                         total_amount=sum(i[3] for i in items), total_cost=0, status="completed", created_at=when)
                db.add(s)
                db.flush()
                for mid, qty, unit, total in items:
                    db.add(SaleItem(sale_id=s.id, medicine_id=mid, medicine_name_en="M", medicine_name_ar="د", quantity=qty,
                                    unit_price=1, unit_cost=0, line_total=total, unit=unit))

            sale(1, noon, [(a.id, 1, "box", 100), (a.id, 5, "tablet", 25), (b.id, 3, "box", 30)])
            sale(2, noon - timedelta(days=40), [(old.id, 99, "box", 990)])  # outside the 14 days of the daily chart
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_period_window_and_unit_conversion(self):
        d = self.c.get("/api/dashboard/summary?period=daily", headers=self.h).json()
        rows = {r["medicine_id"]: r for r in d["best_sellers"]}
        self.assertEqual(rows[self.a_id]["units_sold"], 25)  # 1 box of 20 plus 5 tablets, in tablets
        self.assertEqual(rows[self.a_id]["unit"], "tablet")
        self.assertEqual(rows[self.a_id]["revenue"], 125.0)
        self.assertEqual(rows[self.b_id]["units_sold"], 3)
        self.assertNotIn(self.old_id, rows)
        self.assertEqual(d["best_sellers"][0]["medicine_id"], self.a_id)
        m = self.c.get("/api/dashboard/summary?period=monthly", headers=self.h).json()
        self.assertIn(self.old_id, {r["medicine_id"] for r in m["best_sellers"]})  # 40 days ago is inside six months

    def test_unknown_branch_is_a_404(self):
        r = self.c.get("/api/dashboard/summary?branch_id=9999", headers=self.h)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json()["code"], "branch_not_found")


if __name__ == "__main__":
    unittest.main()
