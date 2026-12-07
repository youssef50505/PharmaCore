"""A local start has to end with an account you can sign in with.

`seed_database` with `PHARMACORE_DEMO_DATA` off and `PHARMACORE_ADMIN_PASSWORD` unset leaves the database empty: no
branch, no user, and the first sign-in answers "Invalid username or password". That reads as a wrong password, not
as "there are no accounts yet", so every local loop that starts the app this way is blind until CI reports it. The
development account closes that, and it exists only when the operator asks for it by name and the production switch
is off.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seeddev_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seeddev.db').as_posix()}"
# The flags this file needs are set per test in setUp and restored in tearDown: popping them at import time moves
# them for every other module collected in the same pytest process, which is how one module's env used to blind the
# next one.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ENV_KEYS = ("PHARMACORE_DEMO_DATA", "PHARMACORE_ADMIN_PASSWORD", "PHARMACORE_DEV_ADMIN", "PHARMACORE_STRICT_CONFIG")


class SeedDevAdminTests(unittest.TestCase):
    def setUp(self):
        self._saved = {k: os.environ.get(k) for k in ENV_KEYS}
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()

    def tearDown(self):
        self.db.close()
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def seed(self):
        result = seed_database(self.db)
        self.db.commit()
        return result

    def test_a_local_start_with_the_flag_creates_an_owner_that_can_sign_in(self):
        os.environ["PHARMACORE_DEV_ADMIN"] = "1"
        result = self.seed()
        self.assertEqual(result["status"], "minimal", result)
        user = self.db.query(User).filter(User.username == "admin").one_or_none()
        self.assertIsNotNone(user, "no owner account was created")
        self.assertEqual(user.role, "admin")
        branch = self.db.query(Branch).filter(Branch.id == user.branch_id).one_or_none()
        self.assertIsNotNone(branch, "the owner has no branch")
        self.assertTrue(branch.is_main, "the default branch is not the main branch")
        client = TestClient(app)
        login = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(login.status_code, 200, login.text)
        token = login.json()["access_token"]
        sheet = client.get("/api/ledger/balance-sheet", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(sheet.status_code, 200, sheet.text)

    def test_without_the_flag_nothing_is_created(self):
        result = self.seed()
        self.assertEqual(result["status"], "wizard", result)
        self.assertEqual(self.db.query(User).count(), 0)
        self.assertEqual(self.db.query(Branch).count(), 0)

    def test_the_production_switch_refuses_the_development_account(self):
        os.environ["PHARMACORE_DEV_ADMIN"] = "1"
        os.environ["PHARMACORE_STRICT_CONFIG"] = "1"
        result = self.seed()
        self.assertEqual(result["status"], "wizard", result)
        self.assertEqual(self.db.query(User).count(), 0)

    def test_an_operator_password_is_never_replaced_by_the_default(self):
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "a-real-owner-password"
        result = self.seed()
        self.assertEqual(result["status"], "minimal", result)
        client = TestClient(app)
        self.assertEqual(client.post("/api/auth/login", json={"username": "admin", "password": "a-real-owner-password"}).status_code, 200)
        self.assertEqual(client.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
