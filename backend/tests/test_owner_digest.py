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

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402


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
        cls.h = {}
        for k, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[k] = {"Authorization": f"Bearer {r.json()['access_token']}"}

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
