"""An owner's per-employee `page:inventory` / `page:expirations` / `page:stockledger` deny must close the
role-gated inventory APIs too, not only the read endpoints that already use require_page."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_invdeny_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'invdeny.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InventoryPageDeny(unittest.TestCase):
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
            cls.h[k] = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': u, 'password': p}).json()['access_token']}"}
        users = cls.c.get("/api/users", headers=cls.h["admin"]).json()
        cls.pid = next(u["id"] for u in users if u["username"] == "pharmacist")

    def _set(self, deny):
        r = self.c.put(f"/api/users/{self.pid}/permissions", headers=self.h["admin"], json={"allow": [], "deny": deny})
        self.assertEqual(r.status_code, 200, r.text)

    def test_page_deny_closes_role_gated_endpoints(self):
        h = self.h["pharmacist"]
        self._set([])
        self.assertEqual(self.c.get("/api/inventory/counts", headers=h).status_code, 200)
        self.assertEqual(self.c.get("/api/inventory/stocktakes", headers=h).status_code, 200)
        self._set(["page:inventory"])
        for path in ("/api/inventory/counts", "/api/inventory/stocktakes", "/api/inventory/expiry-discounts"):
            r = self.c.get(path, headers=h)
            self.assertEqual(r.status_code, 403, path)
            self.assertEqual(r.json()["code"], "page_forbidden", path)
        body = {"medicine_id": 1, "branch_id": 1, "quantity": 1, "movement_type": "adjustment_in"}
        self.assertEqual(self.c.post("/api/inventory/adjust", headers=h, json=body).status_code, 403)
        self.assertEqual(self.c.post("/api/inventory/counts", headers=h, json={"note": "x"}).status_code, 403)
        self.assertEqual(self.c.post("/api/inventory/stocktake", headers=h, json=[{"batch_id": 1, "physical_quantity": 1}]).status_code, 403)
        self._set(["page:expirations"])
        self.assertEqual(self.c.post("/api/expirations/1/action?action=dispose", headers=h).status_code, 403)
        self._set(["page:stockledger"])
        self.assertEqual(self.c.get("/api/inventory/stock-ledger", headers=h).status_code, 403)
        self._set([])
        self.assertEqual(self.c.get("/api/inventory/stock-ledger", headers=h).status_code, 200)


if __name__ == "__main__":
    unittest.main()
