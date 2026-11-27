"""Employment record (hire/termination dates, contract) is owner-only. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_empl_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'empl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class EmploymentTests(unittest.TestCase):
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
        users = self.client.get("/api/users", headers=h).json()
        return next(u for u in users if u["username"] == "pharmacist")

    def test_owner_sets_and_reads(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        r = self.client.put(f"/api/users/{t['id']}", headers=h, json={
            "hire_date": "2024-03-01", "contract_type": "fixed_term", "contract_end_date": "2026-03-01", "contract_notes": "عقد سنتين"})
        self.assertEqual(r.status_code, 200, r.text)
        t = self._target(h)
        self.assertEqual(t["hire_date"], "2024-03-01")
        self.assertEqual(t["contract_type"], "fixed_term")

    def test_termination_before_hire_rejected(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        self.client.put(f"/api/users/{t['id']}", headers=h, json={"hire_date": "2024-03-01"})
        r = self.client.put(f"/api/users/{t['id']}", headers=h, json={"termination_date": "2024-01-01"})
        self.assertEqual(r.status_code, 400)

    def test_bad_contract_type_rejected(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        r = self.client.put(f"/api/users/{t['id']}", headers=h, json={"contract_type": "weird"})
        self.assertEqual(r.status_code, 422)

    def test_non_owner_cannot_write_or_read(self):
        h = self._login("admin", "admin123")
        t = self._target(h)
        self.client.put(f"/api/users/{t['id']}", headers=h, json={"hire_date": "2024-03-01"})
        hm = self._login("shift", "shift123")
        r = self.client.put(f"/api/users/{t['id']}", headers=hm, json={"hire_date": "2020-01-01"})
        self.assertEqual(r.status_code, 403)
        users = self.client.get("/api/users", headers=hm).json()
        for u in users:
            self.assertIsNone(u["hire_date"])


if __name__ == "__main__":
    unittest.main()
