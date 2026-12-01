"""Owner digest endpoint: sales, drawer variance, low stock, expiring soon, pending approvals."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_digest_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'digest.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock
from support import login_headers  # noqa: E402


class OwnerDigestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_digest_shape(self):
        r = self.c.get("/api/kpi/owner-digest?period=daily", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["period"], "daily")
        for key in ("sales", "prev_sales", "drawer_variance", "expiry", "pending_approvals"):
            self.assertIn(key, d)
        self.assertIn("revenue", d["sales"])
        self.assertIn("net_difference", d["drawer_variance"])
        self.assertIn("expiring_soon", d["expiry"])
        self.assertIn("count", d["pending_approvals"])
        self.assertIsInstance(d["low_stock_count"], int)

    def test_low_stock_count_rule(self):
        """A medicine is low when its sellable stock in a branch is at or below min_stock; expired
        batches are not stock and inactive medicines are skipped. Guards the one-query rewrite."""
        from datetime import date, timedelta
        from app.models import Medicine, MedicineBatch
        before = self.c.get("/api/kpi/owner-digest", headers=self.h["admin"]).json()["low_stock_count"]
        db = SessionLocal()
        try:
            def med(tag, min_stock, active=True):
                m = Medicine(name_en=tag, name_ar=tag, barcode="LS" + tag, purchase_price=1, selling_price=2,
                             min_stock=min_stock, is_active=active)
                db.add(m)
                db.flush()
                return m

            def batch(m, qty, days):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="b" + m.barcode, quantity=qty,
                                     initial_quantity=qty, purchase_price=1, status="active",
                                     expiry_date=clock.today() + timedelta(days=days)))

            batch(med("low", 5), 3, 200)
            batch(med("ok", 5), 50, 200)
            batch(med("expiredstock", 5), 40, -10)
            batch(med("inactive", 5, active=False), 1, 200)
            batch(med("outofstock", 5), 0, 200)  # empty but sellable batches: out of stock is at or below the minimum
            db.commit()
        finally:
            db.close()
        after = self.c.get("/api/kpi/owner-digest", headers=self.h["admin"]).json()["low_stock_count"]
        self.assertEqual(after - before, 2)

    def test_weekly_period_and_branch_filter(self):
        r = self.c.get("/api/kpi/owner-digest?period=weekly&branch_id=1", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertEqual(d["period"], "weekly")
        self.assertEqual(d["sales"]["revenue"] >= 0, True)

    def test_admin_only(self):
        r = self.c.get("/api/kpi/owner-digest", headers=self.h["pharmacist"])
        self.assertEqual(r.status_code, 403)
        r = self.c.get("/api/kpi/owner-digest")
        self.assertIn(r.status_code, (401, 403))


if __name__ == "__main__":
    unittest.main()
