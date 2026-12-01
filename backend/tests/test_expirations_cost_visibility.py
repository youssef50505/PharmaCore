"""Cost visibility on the Expirations page API: roles that sell without seeing costs
(assistant, cashier, delivery) get the batch list without cost money even when the owner
granted them the page. Owner and pharmacist keep cost_value and the value aggregates -
the same rule the medicines list, barcode lookup and supplier quotes already follow."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expcost_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expcost.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _rows(payload):
    b = payload["buckets"]
    return b["expired"] + b["critical_30"] + b["warning_90"] + b["safe"]


class ExpirationsCostVisibility(unittest.TestCase):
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
        for k, (u, p) in {"admin": ("admin", "admin123"), "pharmacist": ("pharmacist", "pharma123"),
                          "assistant": ("assistant", "assist123")}.items():
            cls.h[k] = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': u, 'password': p}).json()['access_token']}"}
        users = cls.c.get("/api/users", headers=cls.h["admin"]).json()
        cls.aid = next(u["id"] for u in users if u["username"] == "assistant")

    def test_owner_and_pharmacist_keep_cost(self):
        for role in ("admin", "pharmacist"):
            j = self.c.get("/api/expirations", headers=self.h[role]).json()
            rows = _rows(j)
            self.assertTrue(rows)
            for b in rows:
                self.assertIn("cost_value", b, role)
            self.assertIn("expired_value", j["counts"], role)
            self.assertIn("near_expiry_value", j["counts"], role)

    def test_granted_assistant_sees_no_cost(self):
        r = self.c.put(f"/api/users/{self.aid}/permissions", headers=self.h["admin"],
                       json={"allow": ["page:expirations"], "deny": []})
        self.assertEqual(r.status_code, 200, r.text)
        try:
            resp = self.c.get("/api/expirations", headers=self.h["assistant"])
            self.assertEqual(resp.status_code, 200, resp.text)
            j = resp.json()
            rows = _rows(j)
            self.assertTrue(rows)
            for b in rows:
                self.assertNotIn("cost_value", b)
            self.assertNotIn("expired_value", j["counts"])
            self.assertNotIn("near_expiry_value", j["counts"])
        finally:
            self.c.put(f"/api/users/{self.aid}/permissions", headers=self.h["admin"], json={"allow": [], "deny": []})

    def test_granted_assistant_with_see_profit_sees_cost(self):
        # the explicit see_profit grant wins, same as everywhere else
        r = self.c.put(f"/api/users/{self.aid}/permissions", headers=self.h["admin"],
                       json={"allow": ["page:expirations", "see_profit"], "deny": []})
        self.assertEqual(r.status_code, 200, r.text)
        try:
            j = self.c.get("/api/expirations", headers=self.h["assistant"]).json()
            rows = _rows(j)
            self.assertTrue(rows)
            for b in rows:
                self.assertIn("cost_value", b)
        finally:
            self.c.put(f"/api/users/{self.aid}/permissions", headers=self.h["admin"], json={"allow": [], "deny": []})


if __name__ == "__main__":
    unittest.main()
