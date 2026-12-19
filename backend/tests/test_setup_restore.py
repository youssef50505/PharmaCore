"""First-run restore: the setup wizard can upload and restore a backup only while no account exists."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_setuprestore_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'setuprestore.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from app.modules.auth.setup_token import TOKEN_HEADER, ensure_setup_token  # the one-time setup code (#1975)  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402


def make_old_machine_backup(path: Path) -> Path:
    """A valid backup file from 'the old machine': full schema plus one branch and one owner."""
    tmp_engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(bind=tmp_engine)
    with tmp_engine.begin() as conn:
        conn.execute(Branch.__table__.insert().values(
            id=1, name_en="Old Main", name_ar="الرئيسي القديم", code="BR-MAIN-01", is_main=True))
        conn.execute(User.__table__.insert().values(
            username="oldowner", full_name_en="Old Owner", full_name_ar="المالك القديم",
            password_hash=hash_password("oldowner123"), role="admin", branch_id=1,
            is_active=True, token_version=0))
    tmp_engine.dispose()
    return path


class FirstRunRestoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)  # schema, but deliberately no users: needs_setup
        cls.c = TestClient(app, raise_server_exceptions=False)
        cls.uploaded = None

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        for f in _dbm.BACKUP_DIR.glob("first_run_upload_*"):
            f.unlink(missing_ok=True)
        for f in _dbm.BACKUP_DIR.glob("pre_restore_safety_*"):
            f.unlink(missing_ok=True)

    def test_01_state_needs_setup(self):
        r = self.c.get("/api/setup/state")
        self.assertTrue(r.json()["needs_setup"])

    def test_02_backups_listed_only_during_setup(self):
        r = self.c.get("/api/setup/backups", headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 200)
        self.assertIsInstance(r.json(), list)

    def test_03_upload_rejects_bad_extension(self):
        r = self.c.post("/api/setup/restore-upload", files={"file": ("notes.txt", b"hello", "text/plain")}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "unsupported_backup")

    def test_04_upload_rejects_a_corrupt_db_and_keeps_nothing(self):
        before = {f.name for f in _dbm.BACKUP_DIR.glob("first_run_upload_*")}
        r = self.c.post("/api/setup/restore-upload", files={"file": ("broken.db", b"not a sqlite file at all", "application/octet-stream")}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["code"], "backup_invalid")
        after = {f.name for f in _dbm.BACKUP_DIR.glob("first_run_upload_*")}
        self.assertEqual(before, after)

    def test_05_upload_valid_backup_is_inspected(self):
        src = make_old_machine_backup(TMP / "old_machine.db")
        r = self.c.post("/api/setup/restore-upload", files={"file": ("old_machine.db", src.read_bytes(), "application/octet-stream")}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 200, r.text)
        rep = r.json()
        self.assertIn("first_run_upload_", rep["filename"])
        self.assertEqual(rep["counts"].get("users"), 1)
        type(self).uploaded = rep["filename"]

    def test_06_restore_needs_the_exact_filename_back(self):
        r = self.c.post(f"/api/setup/restore/{self.uploaded}", json={"confirm": "wrong"}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "confirmation_required")

    def test_07_restore_unknown_file_404(self):
        r = self.c.post("/api/setup/restore/nope.db", json={"confirm": "nope.db"}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 404)

    @unittest.skipIf(_dbm.engine.dialect.name != "sqlite",
                     "the fixture is a SQLite backup; the engine-mismatch refusal and the pg restore path are covered elsewhere")
    def test_08_restore_replaces_the_empty_database_and_closes_setup(self):
        r = self.c.post(f"/api/setup/restore/{self.uploaded}", json={"confirm": self.uploaded}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "restored")
        self.assertTrue((_dbm.BACKUP_DIR / r.json()["safety_backup"]).exists())
        # setup is closed now: the restored database has a user
        self.assertFalse(self.c.get("/api/setup/state").json()["needs_setup"])
        r = self.c.get("/api/setup/backups", headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 409)
        # and the restored owner can sign in
        r = self.c.post("/api/auth/login", json={"username": "oldowner", "password": "oldowner123"})
        self.assertEqual(r.status_code, 200, r.text)

    @unittest.skipIf(_dbm.engine.dialect.name != "sqlite", "depends on test_08's restored database")
    def test_09_bootstrap_is_locked_after_restore(self):
        r = self.c.post("/api/setup/bootstrap", headers={TOKEN_HEADER: ensure_setup_token() or ""}, json={
            "pharmacy_name_ar": "ص", "pharmacy_name_en": "P", "branch_name_ar": "ف", "branch_name_en": "B",
            "owner_username": "someone", "owner_full_name_ar": "س", "owner_full_name_en": "S", "owner_password": "password1"})
        self.assertEqual(r.status_code, 409)


if __name__ == "__main__":
    unittest.main()
