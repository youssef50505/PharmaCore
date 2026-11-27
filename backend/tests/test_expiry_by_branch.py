"""Expiry value by branch: totals add up with the expired report, roles gated. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expbr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import clock


class ExpiryByBranchTests(unittest.TestCase):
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
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_matches_batches_and_splits_expired_from_near(self):
        d = self.c.get("/api/reports/expiry-by-branch", headers=self.h["admin"]).json()
        db = SessionLocal()
        try:
            today = clock.today()
            exp = sum((Decimal(str(b.quantity)) * Decimal(str(b.purchase_price)) for b in db.query(MedicineBatch).filter(MedicineBatch.quantity > 0, MedicineBatch.expiry_date <= today)), Decimal("0"))
            near = sum((Decimal(str(b.quantity)) * Decimal(str(b.purchase_price)) for b in db.query(MedicineBatch).filter(MedicineBatch.quantity > 0, MedicineBatch.expiry_date > today, MedicineBatch.expiry_date <= today + timedelta(days=d["near_expiry_days"]))), Decimal("0"))
        finally:
            db.close()
        self.assertAlmostEqual(d["totals"]["expired_value"], float(exp), places=2)
        self.assertAlmostEqual(d["totals"]["near_value"], float(near), places=2)
        self.assertAlmostEqual(d["totals"]["total_at_risk"], float(exp + near), places=2)
        self.assertEqual([b["total_at_risk"] for b in d["branches"]], sorted((b["total_at_risk"] for b in d["branches"]), reverse=True))

    def test_cashier_denied(self):
        self.assertEqual(self.c.get("/api/reports/expiry-by-branch", headers=self.h["cashier"]).status_code, 403)


if __name__ == "__main__":
    unittest.main()
