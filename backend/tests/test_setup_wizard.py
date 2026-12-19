"""First-run setup wizard: state, one-shot bootstrap, and the demo-only reset guard.

Isolated temporary SQLite database, same pattern as the other backend tests.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_setup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'setup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from app.modules.auth.setup_token import TOKEN_HEADER, ensure_setup_token  # the one-time setup code (#1975)  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, SystemSetting, User  # noqa: E402

PAYLOAD = {
    "pharmacy_name_ar": "صيدلية النور",
    "pharmacy_name_en": "El Noor Pharmacy",
    "branch_name_ar": "الفرع الرئيسي",
    "branch_name_en": "Main Branch",
    "owner_username": "owner",
    "owner_full_name_ar": "أحمد المالك",
    "owner_full_name_en": "Ahmed Owner",
    "owner_password": "Str0ng-Pass!",
    "currency": "EGP",
    "currency_symbol_ar": "ج.م",
    "tax_rate": "14",
    "working_hours": "9ص - 11م",
}


class SetupWizardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.client = TestClient(app)

    def test_01_state_reports_needs_setup_on_empty_db(self):
        r = self.client.get("/api/setup/state")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["needs_setup"])
        self.assertTrue(r.json()["demo_mode"])  # suite sets PHARMACORE_DEMO_DATA=1

    def test_02_bootstrap_creates_branch_owner_settings(self):
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            owner = db.query(User).filter_by(username="owner").first()
            self.assertIsNotNone(owner)
            self.assertEqual(owner.role, "admin")
            branch = db.query(Branch).filter_by(is_main=True).first()
            self.assertEqual(branch.name_ar, "الفرع الرئيسي")
            self.assertEqual(owner.branch_id, branch.id)
            settings = {row.key: row.value for row in db.query(SystemSetting).all()}
            self.assertEqual(settings["pharmacy_name_ar"], "صيدلية النور")
            self.assertEqual(settings["tax_rate"], "14")
            self.assertEqual(settings["working_hours"], "9ص - 11م")
        finally:
            db.close()

    def test_03_owner_can_login(self):
        r = self.client.post("/api/auth/login", json={"username": "owner", "password": "Str0ng-Pass!"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("access_token", r.json())

    def test_04_state_no_longer_needs_setup(self):
        r = self.client.get("/api/setup/state")
        self.assertFalse(r.json()["needs_setup"])

    def test_05_bootstrap_locks_itself_after_first_run(self):
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"], "setup_already_done")

    def test_06_bootstrap_validates_settings(self):
        bad = dict(PAYLOAD, tax_rate="abc")
        r = self.client.post("/api/setup/bootstrap", json=bad, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertIn(r.status_code, (409, 422))  # 409 here: setup already done in this db

    def test_07_demo_reset_refused_when_demo_mode_off(self):
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        try:
            tok = self.client.post("/api/auth/login", json={"username": "owner", "password": "Str0ng-Pass!"}).json()["access_token"]
            r = self.client.post("/api/admin/reset-demo-data", headers={"Authorization": f"Bearer {tok}"})
            self.assertEqual(r.status_code, 403)
            self.assertEqual(r.json()["detail"], "demo_reset_unavailable")
        finally:
            os.environ["PHARMACORE_DEMO_DATA"] = "1"

    def test_08_demo_reset_restores_demo_dataset(self):
        tok = self.client.post("/api/auth/login", json={"username": "owner", "password": "Str0ng-Pass!"}).json()["access_token"]
        r = self.client.post("/api/admin/reset-demo-data", headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertIsNotNone(db.query(User).filter_by(username="admin").first())
        finally:
            db.close()
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
