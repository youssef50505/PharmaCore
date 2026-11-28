"""Adversarial authorization probes: cross-branch quick switch, capability escalation, branchless accounts."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_authz_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'authz.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _user(db, username, role, branch_id, pw="pw12345678", **kw):
    u = User(username=username, full_name_en=username, full_name_ar=username, password_hash=hash_password(pw),
             role=role, branch_id=branch_id, is_active=True, **kw)
    db.add(u)
    db.commit()
    return u


class AuthzHuntTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.b1 = db.query(User).filter(User.username == "admin").first().branch_id
            b2 = Branch(name_en="B2", name_ar="B2", code="B2")
            db.add(b2)
            db.commit()
            cls.b2 = b2.id
            cls.staff_a = _user(db, "staff_a", "assistant", cls.b1).id
            cls.staff_b = _user(db, "staff_b", "assistant", cls.b2).id
            cls.mgr = _user(db, "mgr_a", "shift_manager", cls.b1, perm_allow='["manage_staff"]').id
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _fresh(self, role="assistant", branch=None, **kw):
        import uuid
        db = SessionLocal()
        try:
            u = _user(db, "u" + uuid.uuid4().hex[:8], role, branch or self.b1, **kw)
            return type("U", (), {"id": u.id, "username": u.username})
        finally:
            db.close()

    def _login(self, u, p="pw12345678"):
        r = self.c.post("/api/auth/login", json={"username": u, "password": p})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_switch_to_other_branch_user_is_refused(self):
        a = self._fresh()
        h = self._login(a.username)
        r = self.c.post("/api/auth/switch", json={"user_id": self.staff_b}, headers=h)
        self.assertEqual(r.status_code, 403, r.text)
        r = self.c.post("/api/auth/switch", json={"user_id": self.staff_b, "password": "pw12345678"}, headers=h)
        self.assertEqual(r.status_code, 403, r.text)

    def test_switch_inside_branch_still_works(self):
        other = self._fresh().id
        h = self._login(self._fresh().username)
        r = self.c.post("/api/auth/switch", json={"user_id": other}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_manager_cannot_grant_capability_he_does_not_hold(self):
        t = self._fresh().id
        h = self._login("mgr_a")
        r = self.c.put(f"/api/users/{t}/permissions", json={"allow": ["finance"], "deny": []}, headers=h)
        self.assertEqual(r.status_code, 403, r.text)
        r = self.c.put(f"/api/users/{t}/permissions", json={"allow": ["manage_staff"], "deny": []}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)  # he holds it himself

    def test_manager_cannot_strip_branch_from_staff(self):
        t = self._fresh().id
        h = self._login("mgr_a")
        r = self.c.put(f"/api/users/{t}", json={"branch_id": None}, headers=h)
        self.assertEqual(r.status_code, 400, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(User, t).branch_id, self.b1)
        finally:
            db.close()

    def test_owner_cannot_leave_staff_without_branch(self):
        t = self._fresh().id
        h = self._login("admin", "admin123")
        r = self.c.put(f"/api/users/{t}", json={"branch_id": None}, headers=h)
        self.assertEqual(r.status_code, 400, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(User, t).branch_id, self.b1)
        finally:
            db.close()

    def test_alert_scan_is_for_roles_that_handle_stock(self):
        # shift_manager and inventory_manager are folded into pharmacist (#259); the endpoint allows pharmacist.
        for role, want in (("assistant", 403), ("delivery", 403), ("pharmacist", 200)):
            u = self._fresh(role)
            r = self.c.post("/api/notifications/scan", headers=self._login(u.username))
            self.assertEqual(r.status_code, want, (role, r.text))
        r = self.c.post("/api/notifications/scan", headers=self._login("admin", "admin123"))
        self.assertEqual(r.status_code, 200)


if __name__ == "__main__":
    unittest.main()
