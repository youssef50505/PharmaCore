"""Review: a manager with manage_staff must not set pay (salary, overtime terms) for anyone; the
owner alone changes them (salary was already owner-only on update, but not on create or overtime)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_staffpay_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StaffPayFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.client = TestClient(app)
        cls.tok, cls.me = {}, {}
        for u, p in (("admin", "admin123"), ("shift", "shift123")):
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            cls.tok[u] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.me[u] = r.json()["user"]
        r = cls.client.put(f"/api/users/{cls.me['shift']['id']}/permissions", json={"allow": ["manage_staff"], "deny": []}, headers=cls.tok["admin"])
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def send(self, user, method, path, body=None, headers=None):
        h = dict(self.tok[user]); h.update(headers or {})
        return self.client.request(method, path, json=body, headers=h)

    def _new(self, name, role="assistant"):
        r = self.send("shift", "POST", "/api/users", {"username": name, "password": "secret99", "full_name_en": "N", "full_name_ar": "ن", "role": role})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _etag(self, uid):
        return next(u for u in self.send("admin", "GET", "/api/users").json() if u["id"] == uid)["etag"]

    def test_manager_cannot_create_with_salary(self):
        body = {"username": "paid_by_mgr", "password": "secret99", "full_name_en": "P", "full_name_ar": "ب", "role": "assistant", "salary": 9000}
        self.assertEqual(self.send("shift", "POST", "/api/users", body).status_code, 403)

    def test_owner_can_create_with_salary(self):
        body = {"username": "paid_by_owner", "password": "secret99", "full_name_en": "P", "full_name_ar": "ب", "role": "assistant",
                "salary": 5000, "branch_id": self.me["shift"]["branch_id"]}
        self.assertEqual(self.send("admin", "POST", "/api/users", body).status_code, 200)

    def test_manager_cannot_change_overtime_terms(self):
        uid = self._new("ot_target")
        for body in ({"overtime_multiplier": 3}, {"overtime_limit_hours": 200}):
            r = self.send("shift", "PUT", f"/api/users/{uid}", body, {"If-Match": self._etag(uid)})
            self.assertEqual(r.status_code, 403, (body, r.text))

    def test_owner_can_change_overtime_terms(self):
        uid = self._new("ot_target2")
        r = self.send("admin", "PUT", f"/api/users/{uid}", {"overtime_multiplier": 2}, {"If-Match": self._etag(uid)})
        self.assertEqual(r.status_code, 200, r.text)

    def test_null_name_is_a_client_error_not_500(self):
        uid = self._new("null_name")
        r = self.send("shift", "PUT", f"/api/users/{uid}", {"full_name_en": None}, {"If-Match": self._etag(uid)})
        self.assertLess(r.status_code, 500, r.text)
        self.assertGreaterEqual(r.status_code, 400)


if __name__ == "__main__":
    unittest.main()
