"""Assistants and cashiers sell, but never see what a medicine costs: purchase price, margin and unit costs
are removed from the medicine list, barcode lookup, CSV export and stock history. Pharmacist and owner keep them."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_costhide_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'costhide.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123")}


class AssistantCostHidden(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).first()
            cls.mid, cls.barcode = med.id, med.barcode
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def get(self, role, path):
        return self.c.get(path, headers=self.h[role])

    def test_assistant_and_cashier_get_no_cost(self):
        for role in ("assistant", "cashier"):
            listing = self.get(role, "/api/medicines").json()
            self.assertTrue(listing)
            for m in listing:
                self.assertNotIn("purchase_price", m, role)
                self.assertNotIn("margin_percent", m, role)
                self.assertIn("selling_price", m)
                for b in m["batches"]:
                    self.assertNotIn("purchase_price", b, role)
            one = self.get(role, f"/api/medicines/barcode/{self.barcode}").json()
            self.assertNotIn("purchase_price", one)
            self.assertNotIn("purchase_price", self.get(role, "/api/medicines/export/csv").text.splitlines()[0])
            for mv in self.get(role, f"/api/medicines/{self.mid}/history").json():
                self.assertNotIn("unit_cost", mv)

    def test_pharmacist_and_owner_keep_cost(self):
        for role in ("pharmacist", "admin"):
            m = self.get(role, "/api/medicines").json()[0]
            self.assertIn("purchase_price", m)
            self.assertIn("margin_percent", m)
            self.assertIn("purchase_price", self.get(role, "/api/medicines/export/csv").text.splitlines()[0])
            hist = self.get(role, f"/api/medicines/{self.mid}/history").json()
            self.assertTrue(all("unit_cost" in mv for mv in hist))


if __name__ == "__main__":
    unittest.main()
