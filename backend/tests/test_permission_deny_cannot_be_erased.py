"""A deny the owner placed on an account cannot be erased by a peer manager.

The rule, written once here so nobody has to rediscover it (see
app/modules/hr/users_service.py, update_user_permissions):

    A non-owner may only add or remove permission entries within their own scope.
    Adding a deny needs the same "you must hold it" test as granting an allow, and
    removing a deny needs the actor to be the one who placed it. A deny a manager
    could not have set themselves, they cannot clear either.

Before the fix the guard only read `allow`, so `PUT /api/users/{id}/permissions
{"allow": [], "deny": []}` by any holder of manage_staff silently wiped every deny
the owner had set on that account. The critic's sequence is the first test.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_deny_erase_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'deny_erase.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PW = "pw12345678"


def _user(db, username, role, branch_id, **kw):
    u = User(username=username, full_name_en=username, full_name_ar=username,
             password_hash=hash_password(PW), role=role, branch_id=branch_id, is_active=True, **kw)
    db.add(u)
    db.commit()
    return u


class PermissionDenyCannotBeErasedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.b1 = db.query(User).filter(User.username == "admin").first().branch_id
            # The manager in the critic's repro: a pharmacist, so his role already carries the
            # employees and reports pages, and manage_staff is granted on top of it.
            cls.mgr = _user(db, "mgr1", "pharmacist", cls.b1, perm_allow='["manage_staff"]').id
            cls.victim = _user(db, "victim1", "pharmacist", cls.b1).id
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- helpers -----------------------------------------------------------
    def _login(self, username, password=PW):
        r = self.c.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _fresh(self, role="pharmacist"):
        import uuid
        db = SessionLocal()
        try:
            u = _user(db, "v" + uuid.uuid4().hex[:8], role, self.b1)
            return u.id
        finally:
            db.close()

    def _stored(self, user_id):
        db = SessionLocal()
        try:
            u = db.get(User, user_id)
            return sorted(json.loads(u.perm_deny or "[]")), sorted(json.loads(u.perm_allow or "[]"))
        finally:
            db.close()

    def _audit_rows(self, user_id):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(
                AuditLog.action == "PERMISSIONS_UPDATED", AuditLog.entity_id == str(user_id)
            ).count()
        finally:
            db.close()

    # --- the critic's exact sequence ---------------------------------------
    def test_a_manager_cannot_erase_a_deny_the_owner_set(self):
        owner = self._login("admin", "admin123")
        victim = self._fresh()
        # 1. the owner grants the manager manage_staff (he already has it; this is the repro's step)
        r = self.c.put(f"/api/users/{self.mgr}/permissions", json={"allow": ["manage_staff"], "deny": []}, headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        # 2. the owner denies the victim two pages
        r = self.c.put(f"/api/users/{victim}/permissions",
                       json={"allow": [], "deny": ["page:employees", "page:reports"]}, headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored(victim)[0], ["page:employees", "page:reports"])
        audit_before = self._audit_rows(victim)

        # 3. the manager sends the empty PUT that used to erase both denies
        h = self._login("mgr1")
        r = self.c.put(f"/api/users/{victim}/permissions", json={"allow": [], "deny": []}, headers=h)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("permission_deny_exceeds_own", r.text)

        # 4. the denies are still stored, and the refusal wrote nothing to the audit trail
        self.assertEqual(self._stored(victim)[0], ["page:employees", "page:reports"])
        self.assertEqual(self._audit_rows(victim), audit_before)

    def test_the_owner_can_still_clear_his_own_deny(self):
        owner = self._login("admin", "admin123")
        victim = self._fresh()
        r = self.c.put(f"/api/users/{victim}/permissions",
                       json={"allow": [], "deny": ["page:reports"]}, headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.put(f"/api/users/{victim}/permissions", json={"allow": [], "deny": []}, headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored(victim)[0], [])

    def test_a_manager_can_remove_a_deny_he_set_himself(self):
        # The rule must not freeze the deny list against its own author.
        victim = self._fresh()
        h = self._login("mgr1")
        r = self.c.put(f"/api/users/{victim}/permissions",
                       json={"allow": [], "deny": ["page:reports"]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored(victim)[0], ["page:reports"])
        r = self.c.put(f"/api/users/{victim}/permissions", json={"allow": [], "deny": []}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored(victim)[0], [])

    def test_a_manager_cannot_deny_what_he_does_not_hold(self):
        # The add side is scoped the same way the grant side already is.
        victim = self._fresh()
        h = self._login("mgr1")
        r = self.c.put(f"/api/users/{victim}/permissions", json={"allow": [], "deny": ["finance"]}, headers=h)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self._stored(victim)[0], [])

    def test_a_manager_may_echo_the_deny_list_back_unchanged(self):
        # Reading the account and writing it back must keep working, or the staff page breaks.
        owner = self._login("admin", "admin123")
        victim = self._fresh()
        r = self.c.put(f"/api/users/{victim}/permissions",
                       json={"allow": [], "deny": ["page:reports"]}, headers=owner)
        self.assertEqual(r.status_code, 200, r.text)
        h = self._login("mgr1")
        r = self.c.put(f"/api/users/{victim}/permissions",
                       json={"allow": [], "deny": ["page:reports"]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._stored(victim)[0], ["page:reports"])


if __name__ == "__main__":
    unittest.main()
