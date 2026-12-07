"""manage_staff is meant for running one branch's staff. Without scope checks a shift
manager holding the override could mint admin accounts, reset anyone's password and
edit other branches' employees. These tests pin the scope down."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_scope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'scope.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ManageStaffScopeTests(unittest.TestCase):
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
        cls.tok = {}
        cls.me = {}
        for u, p in (("admin", "admin123"), ("shift", "shift123"), ("inventory", "inv123")):
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, (u, r.text)
            cls.tok[u] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.me[u] = r.json()["user"]
        # grant the shift manager manage_staff for these tests
        sm_id = cls.me["shift"]["id"]
        r = cls.client.put(f"/api/users/{sm_id}/permissions", json={"allow": ["manage_staff"], "deny": []}, headers=cls.tok["admin"])
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def send(self, user, method, path, body=None):
        return self.client.request(method, path, json=body, headers=self.tok[user])

    def test_shift_manager_cannot_create_an_admin(self):
        body = {"username": "evil_admin", "password": "secret99", "full_name_en": "E", "full_name_ar": "E",
                "role": "admin", "branch_id": self.me["shift"]["branch_id"]}
        self.assertEqual(self.send("shift", "POST", "/api/users", body).status_code, 403)

    def test_shift_manager_cannot_create_in_another_branch(self):
        other = self.me["inventory"]["branch_id"]  # Maadi branch, not the shift manager's
        self.assertNotEqual(other, self.me["shift"]["branch_id"])
        body = {"username": "far_user", "password": "secret99", "full_name_en": "F", "full_name_ar": "F",
                "role": "assistant", "branch_id": other}
        self.assertEqual(self.send("shift", "POST", "/api/users", body).status_code, 403)

    def test_shift_manager_create_defaults_to_own_branch(self):
        body = {"username": "branch_default_user", "password": "secret99", "full_name_en": "B", "full_name_ar": "B", "role": "assistant"}
        r = self.send("shift", "POST", "/api/users", body)
        self.assertEqual(r.status_code, 200, r.text)
        users = self.send("admin", "GET", "/api/users").json()
        created = next(u for u in users if u["username"] == "branch_default_user")
        self.assertEqual(created["branch_id"], self.me["shift"]["branch_id"])

    def _user_id(self, username):
        with SessionLocal() as db:
            return db.query(User).filter(User.username == username).first().id

    def _ensure_local_user(self):
        body = {"username": "local_user", "password": "secret99", "full_name_en": "L", "full_name_ar": "L", "role": "assistant"}
        with SessionLocal() as db:
            exists = db.query(User).filter(User.username == "local_user").first() is not None
        if not exists:  # several tests share this user
            r = self.send("shift", "POST", "/api/users", body)
            self.assertEqual(r.status_code, 200, r.text)
        return self._user_id("local_user")

    def test_shift_manager_cannot_edit_another_branchs_user(self):
        inv_id = self._user_id("inventory")
        r = self.send("shift", "PUT", f"/api/users/{inv_id}", {"phone": "0000"})
        self.assertEqual(r.status_code, 403, r.text)

    def test_shift_manager_cannot_promote_to_admin_or_reset_admin(self):
        admin_id = self._user_id("admin")
        r = self.send("shift", "PUT", f"/api/users/{admin_id}", {"password": "hacked123"})
        self.assertEqual(r.status_code, 403, r.text)
        local_id = self._ensure_local_user()
        r = self.send("shift", "PUT", f"/api/users/{local_id}", {"role": "admin"})
        self.assertEqual(r.status_code, 403, r.text)

    def test_shift_manager_can_edit_own_branch_staff(self):
        local_id = self._ensure_local_user()
        r = self.send("shift", "PUT", f"/api/users/{local_id}", {"phone": "0100"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_shift_manager_cannot_touch_admin_permissions(self):
        admin_id = self._user_id("admin")
        r = self.send("shift", "PUT", f"/api/users/{admin_id}/permissions", {"allow": [], "deny": ["see_profit"]})
        self.assertEqual(r.status_code, 403, r.text)

    def test_admin_is_unrestricted(self):
        body = {"username": "second_admin", "password": "secret99", "full_name_en": "A2", "full_name_ar": "A2", "role": "admin", "salary": 0}
        self.assertEqual(self.send("admin", "POST", "/api/users", body).status_code, 200)


if __name__ == "__main__":
    unittest.main()


class BranchRequirementTests(unittest.TestCase):
    """Owner decision: a non-admin account must always belong to a branch. Branchless
    non-admins are blocked with a clear Arabic error and flagged to the owner."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="lost", password_hash=__import__("app.core.security", fromlist=["hash_password"]).hash_password("lost12345"),
                        full_name_en="Lost", full_name_ar="Lost", role="assistant", branch_id=None))
            db.commit()
        finally:
            db.close()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.admin = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.client.post("/api/auth/login", json={"username": "lost", "password": "lost12345"})
        assert r.status_code == 200, r.text
        cls.lost = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_admin_creating_non_admin_without_branch_gets_arabic_400(self):
        body = {"username": "nobranch1", "password": "secret99", "full_name_en": "N", "full_name_ar": "N", "role": "assistant"}
        r = self.client.post("/api/users", json=body, headers=self.admin)
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("فرع", r.json()["detail"])

    def test_admin_can_still_create_admin_without_branch(self):
        body = {"username": "third_admin", "password": "secret99", "full_name_en": "A3", "full_name_ar": "A3", "role": "admin", "salary": 0}
        self.assertEqual(self.client.post("/api/users", json=body, headers=self.admin).status_code, 200)

    def test_branchless_user_is_blocked_with_arabic_error(self):
        for path in ("/api/dashboard/summary", "/api/medicines", "/api/attendance/me", "/api/notifications"):
            r = self.client.get(path, headers=self.lost)
            self.assertEqual(r.status_code, 403, f"{path}: {r.text}")
            self.assertIn("فرع", r.json()["detail"], path)

    def test_branchless_user_can_still_identify_himself(self):
        r = self.client.get("/api/auth/me", headers=self.lost)
        self.assertEqual(r.status_code, 200, r.text)

    def test_users_list_flags_branchless_staff_for_the_owner(self):
        users = self.client.get("/api/users", headers=self.admin).json()
        lost = next(u for u in users if u["username"] == "lost")
        self.assertTrue(lost.get("needs_branch"), lost)
        admin_row = next(u for u in users if u["username"] == "admin")
        self.assertFalse(admin_row.get("needs_branch"), admin_row)

    def test_create_password_min_length_is_8(self):
        body = {"username": "shortpw", "password": "short12", "full_name_en": "S", "full_name_ar": "S", "role": "assistant", "branch_id": 1}
        r = self.client.post("/api/users", json=body, headers=self.admin)
        self.assertEqual(r.status_code, 422, r.text)
