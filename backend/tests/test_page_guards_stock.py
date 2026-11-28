"""Stock, expiry and supplier READ endpoints answer only to roles that own the page.
Cost, stock value and supplier money must not reach delivery (dashboard + hours only) or assistants (no inventory pages)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pageguard_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pageguard.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "delivery": ("delivery", "deliver123")}
READS = ["/api/inventory/overview", "/api/expirations", "/api/suppliers", "/api/suppliers/{sid}/payments",
         "/api/suppliers/{sid}/statement", "/api/suppliers/{sid}/price-history", "/api/purchases"]


class PageGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.sid = db.query(Supplier.id).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def get(self, role, path):
        return self.c.get(path.format(sid=self.sid), headers=self.h[role])

    def test_delivery_and_assistant_are_refused(self):
        for role in ("delivery", "assistant"):
            for path in READS:
                self.assertEqual(self.get(role, path).status_code, 403, (role, path))

    def test_owner_and_pharmacist_still_read(self):
        for role in ("admin", "pharmacist"):
            for path in READS:
                self.assertEqual(self.get(role, path).status_code, 200, (role, path))

    def test_stock_cost_value_and_profit_are_owner_only(self):
        owner = self.get("admin", "/api/inventory/overview").json()["valuation"]
        self.assertIn("cost_value", owner)
        self.assertIn("potential_profit", owner)
        staff = self.get("pharmacist", "/api/inventory/overview").json()["valuation"]
        self.assertNotIn("cost_value", staff)
        self.assertNotIn("potential_profit", staff)
        self.assertIn("total_active_units", staff)


if __name__ == "__main__":
    unittest.main()
