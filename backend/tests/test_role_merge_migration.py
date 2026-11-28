"""The 4-role merge: retired roles fold into MERGED_ROLES at startup, reversibly."""
import unittest

from sqlalchemy import text

from fastapi.testclient import TestClient

from app.core.database import Base, SessionLocal, engine
from app.main import app  # noqa: F401  (app import loads models)
from support import run_closing_migration
from app.models import User
from app.core.permissions import ROLES, MERGED_ROLES
from app.modules.platform.seed import seed_database


class RoleMergeMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()

    def setUp(self):
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM users WHERE username LIKE 'mergetest%'"))

    def _mk(self, username, role):
        with engine.begin() as conn:
            conn.execute(
                text("INSERT INTO users (username, password_hash, full_name_en, full_name_ar, role, is_active, token_version)"
                     " VALUES (:u, 'x', :u, :u, :r, TRUE, 0)"),
                {"u": username, "r": role},
            )

    def _get(self, username):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == username).first()
            return (u.role, u.previous_role) if u else None
        finally:
            db.close()

    def test_1_four_roles_only(self):
        self.assertEqual(set(ROLES), {"admin", "pharmacist", "assistant", "delivery"})
        self.assertEqual(MERGED_ROLES, {"cashier": "assistant", "shift_manager": "pharmacist", "inventory_manager": "pharmacist"})

    def test_2_seed_has_no_retired_roles(self):
        db = SessionLocal()
        try:
            roles = {u.role for u in db.query(User).all()}
            self.assertTrue(roles <= set(ROLES), f"seed left retired roles: {roles - set(ROLES)}")
        finally:
            db.close()

    def test_3_merge_moves_old_roles_and_keeps_previous(self):
        self._mk("mergetest_shift", "shift_manager")
        self._mk("mergetest_inv", "inventory_manager")
        self._mk("mergetest_cash", "cashier")
        run_closing_migration(engine)
        self.assertEqual(self._get("mergetest_shift"), ("pharmacist", "shift_manager"))
        self.assertEqual(self._get("mergetest_inv"), ("pharmacist", "inventory_manager"))
        self.assertEqual(self._get("mergetest_cash"), ("assistant", "cashier"))

    def test_4_merge_is_reversible_with_documented_sql(self):
        self._mk("mergetest_rev", "inventory_manager")
        run_closing_migration(engine)
        self.assertEqual(self._get("mergetest_rev"), ("pharmacist", "inventory_manager"))
        with engine.begin() as conn:
            conn.execute(text("UPDATE users SET role = previous_role, previous_role = NULL"
                              " WHERE previous_role IN ('cashier', 'shift_manager', 'inventory_manager')"))
        self.assertEqual(self._get("mergetest_rev"), ("inventory_manager", None))
        # restore the merged state so later tests in this process see the migrated world
        run_closing_migration(engine)
        self.assertEqual(self._get("mergetest_rev"), ("pharmacist", "inventory_manager"))

    def test_0_api_rejects_retired_roles(self):
        """POST and PUT /api/users both reject retired role names with 400 Unknown role."""
        c = TestClient(app)
        r = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        for old_role in ("cashier", "shift_manager", "inventory_manager"):
            r = c.post("/api/users", headers=h, json={"username": f"mergetest_bad_{old_role}", "password": "secret99",
                                                      "full_name_en": "B", "full_name_ar": "B", "role": old_role})
            self.assertEqual(r.status_code, 400, (old_role, r.text))
            uid = c.get("/api/users", headers=h).json()[0]["id"]
            r = c.put(f"/api/users/{uid}", headers=h, json={"role": old_role})
            self.assertEqual(r.status_code, 400, (old_role, r.text))

    def test_5_merge_is_idempotent(self):
        self._mk("mergetest_idem", "shift_manager")
        run_closing_migration(engine)
        run_closing_migration(engine)
        self.assertEqual(self._get("mergetest_idem"), ("pharmacist", "shift_manager"))


if __name__ == "__main__":
    unittest.main()
