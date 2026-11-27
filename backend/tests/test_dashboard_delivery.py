"""The delivery role's dashboard must not expose pharmacy-wide sales, stock value or
recent transactions with customer names. The UI only renders his own hours."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_del_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'del.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DeliveryDashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "delivery", "password": "deliver123"})
        assert r.status_code == 200, r.text
        cls.tok = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_delivery_dashboard_is_minimal(self):
        r = self.client.get("/api/dashboard/summary", headers=self.tok)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data.get("role_view"), "hours")
        for key in ("kpis", "sales_chart", "best_sellers", "recent_transactions", "low_stock_alerts"):
            self.assertNotIn(key, data, f"delivery dashboard leaks {key}")

    def test_delivery_cannot_open_another_branch_dashboard(self):
        # branch isolation stays enforced for delivery too
        r = self.client.get("/api/dashboard/summary?branch_id=9999", headers=self.tok)
        self.assertEqual(r.status_code, 403, r.text)


if __name__ == "__main__":
    unittest.main()
