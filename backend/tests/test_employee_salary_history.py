"""Salary history: recorded on every salary change, readable by the owner only. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salh_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'salh.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SalaryHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        seed_database(db)
        db.close()
        cls.client = TestClient(app)

    def _login(self, u, p):
        r = self.client.post("/api/auth/login", json={"username": u, "password": p})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _target(self, h):
        return next(u for u in self.client.get("/api/users", headers=h).json() if u["username"] == "pharmacist")

    def test_change_is_recorded_for_owner(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        new = float(t["salary"]) + 500
        r = self.client.put(f"/api/users/{t['id']}", headers=h, json={"salary": new, "salary_reason": "ترقية"})
        self.assertEqual(r.status_code, 200, r.text)
        hist = self.client.get(f"/api/users/{t['id']}/salary-history", headers=h).json()
        self.assertEqual(hist[0]["new_salary"], new)
        self.assertEqual(hist[0]["old_salary"], t["salary"])
        self.assertEqual(hist[0]["reason"], "ترقية")
        self.assertEqual(hist[0]["changed_by"], "admin")

    def test_same_salary_not_recorded(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        before = len(self.client.get(f"/api/users/{t['id']}/salary-history", headers=h).json())
        self.client.put(f"/api/users/{t['id']}", headers=h, json={"salary": t["salary"]})
        after = len(self.client.get(f"/api/users/{t['id']}/salary-history", headers=h).json())
        self.assertEqual(before, after)

    def test_non_owner_blocked(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        hm = self._login("shift", "shift123")
        self.assertEqual(self.client.get(f"/api/users/{t['id']}/salary-history", headers=hm).status_code, 403)
        r = self.client.put(f"/api/users/{t['id']}", headers=hm, json={"salary": 99999})
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
