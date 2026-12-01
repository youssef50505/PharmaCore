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

    def test_low_stock_counts_loose_tablets(self):
        """Loose tablets count toward the minimum, like the alert and the dashboard card: a medicine kept
        only in opened boxes (whole-box quantity 0) is not low when its loose tablets cover min_stock."""
        from datetime import timedelta
        from app.models import Medicine, MedicineBatch
        before = self.c.get("/api/kpi/owner-digest", headers=self.h["admin"]).json()["low_stock_count"]
        db = SessionLocal()
        try:
            def med100(tag):
                # 10 strips x 10 tablets = 100 tablets per box; min_stock 2 boxes = 200 tablets
                m = Medicine(name_en=tag, name_ar=tag, barcode="LSL" + tag, purchase_price=1, selling_price=2,
                             min_stock=2, is_active=True, strips_per_box=10, tablets_per_strip=10)
                db.add(m)
                db.flush()
                return m

            def opened_box(m, loose):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="b" + m.barcode, quantity=0,
                                     loose_units=loose, initial_quantity=1, purchase_price=1, status="active",
                                     expiry_date=clock.today() + timedelta(days=200)))

            opened_box(med100("looseplenty"), 300)   # 300 tablets > 200: stocked, even with no whole box
            opened_box(med100("loosescarce"), 150)   # 150 tablets <= 200: low
            db.commit()
        finally:
            db.close()
        after = self.c.get("/api/kpi/owner-digest", headers=self.h["admin"]).json()["low_stock_count"]
        self.assertEqual(after - before, 1)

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
