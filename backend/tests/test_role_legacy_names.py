"""A retired role name still creates the right account.

`cashier`, `shift_manager` and `inventory_manager` were merged into the four roles, and every endpoint answers to
the old names through ROLE_ALIASES. The create and edit paths were the one place that did not: a payload carrying
"cashier" was refused with "Unknown role", so an older client or a staff import that still sends the old name could
not add or edit an account at all, and the message did not say what to send instead. The name now lands on the role
it was merged into and is kept in users.previous_role, the same column the startup merge uses for a reversal.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_legacyrole_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'legacyrole.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LegacyRoleNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _create(self, username, role):
        return self.c.post("/api/users", headers=self.h, json={
            "username": username, "password": "Legacy-Pass-1", "full_name_en": "Legacy Name",
            "full_name_ar": "اسم قديم", "role": role, "branch_id": self.branch_id})

    def _user(self, username):
        db = SessionLocal()
        try:
            return db.query(User).filter(User.username == username).one()
        finally:
            db.close()

    def test_a_cashier_payload_creates_an_assistant(self):
        r = self._create("legacycashier", "cashier")
        self.assertEqual(r.status_code, 200, r.text)
        u = self._user("legacycashier")
        self.assertEqual(u.role, "assistant", "the retired cashier role is the assistant role")
        self.assertEqual(u.previous_role, "cashier", "the name it came in as is kept for a reversal")

    def test_the_name_is_matched_case_and_space_insensitively(self):
        r = self._create("legacycashier2", "  Cashier ")
        self.assertEqual(r.status_code, 200, r.text)
        u = self._user("legacycashier2")
        self.assertEqual((u.role, u.previous_role), ("assistant", "cashier"))

    def test_a_shift_manager_payload_creates_a_pharmacist(self):
        r = self._create("legacyshiftmgr", "shift_manager")
        self.assertEqual(r.status_code, 200, r.text)
        u = self._user("legacyshiftmgr")
        self.assertEqual((u.role, u.previous_role), ("pharmacist", "shift_manager"))

    def test_an_unknown_role_is_still_refused(self):
        r = self._create("legacybogus", "wizard")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "role_invalid")

    def test_an_edit_carrying_the_old_name_lands_on_the_new_role(self):
        created = self._create("legacyedit", "assistant")
        self.assertEqual(created.status_code, 200, created.text)
        user_id = created.json()["id"]
        r = self.c.put(f"/api/users/{user_id}", headers=self.h, json={"role": "inventory_manager"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._user("legacyedit").role, "pharmacist")


if __name__ == "__main__":
    unittest.main()
