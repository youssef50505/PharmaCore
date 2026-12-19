"""#1975 - the first-run setup is guarded by a one-time code printed on the server console.

A fresh deployment has no account, so the wizard that creates the first one is reachable by anything on the shop
network. The code is required on every setup write (and on the backup list, which leaks filenames), is deleted when
setup finishes, and is never written to a log or echoed back in a refusal.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_setuptok_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'setuptok.db').as_posix()}"
TEST_BACKUP_DIR = TMP / "backups"  # conftest points BACKUP_DIR here for this module, not the shared session dir
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.auth import setup_token  # noqa: E402
from app.modules.auth.setup_token import TOKEN_HEADER  # noqa: E402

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


class SetupTokenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        setup_token.token_path().unlink(missing_ok=True)

    def users(self) -> int:
        db = SessionLocal()
        try:
            return db.query(User).count()
        finally:
            db.close()

    def code(self) -> str:
        return setup_token.ensure_setup_token() or ""

    # --- the code is required ---------------------------------------------------------------------------------
    def test_bootstrap_without_the_code_is_refused_and_creates_nothing(self):
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD)
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "setup_token_required")
        self.assertEqual(self.users(), 0, "a stranger on the LAN must not be able to create the owner account")
        self.assertTrue(setup_token.token_path().exists(), "a refused attempt must not burn the code")

    def test_a_wrong_code_is_refused(self):
        self.code()
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: "not-the-code"})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(self.users(), 0)

    def test_the_refusal_never_echoes_what_was_sent(self):
        self.code()
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: "leaky-guess-123"})
        self.assertNotIn("leaky-guess-123", r.text)

    def test_the_right_code_bootstraps_once_and_is_consumed(self):
        code = self.code()
        self.assertTrue(code)
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: code})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.users(), 1)
        self.assertFalse(setup_token.token_path().exists(), "a spent code must not stay on disk")
        again = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: code})
        self.assertEqual(again.status_code, 409, again.text)

    def test_the_backup_list_needs_the_code_too(self):
        code = self.code()
        self.assertEqual(self.client.get("/api/setup/backups").status_code, 403)
        r = self.client.get("/api/setup/backups", headers={TOKEN_HEADER: code})
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_upload_and_the_restore_need_the_code(self):
        self.code()
        self.assertEqual(self.client.post("/api/setup/restore-upload",
                                          files={"file": ("x.db", b"x", "application/octet-stream")}).status_code, 403)
        self.assertEqual(self.client.post("/api/setup/restore/x.db", json={"confirm": "x.db"}).status_code, 403)

    # --- a broken code file is refused, never silently replaced ------------------------------------------------
    def test_an_empty_code_file_refuses_setup_instead_of_printing_a_new_code(self):
        setup_token.token_path().parent.mkdir(parents=True, exist_ok=True)
        setup_token.token_path().write_text("", encoding="utf-8")
        r = self.client.post("/api/setup/bootstrap", json=PAYLOAD, headers={TOKEN_HEADER: "anything"})
        self.assertEqual(r.status_code, 503, r.text)
        self.assertEqual(r.json()["code"], "setup_token_unreadable")
        self.assertEqual(setup_token.token_path().read_text(encoding="utf-8"), "",
                         "a new code in silence would leave the owner reading one that is not live")
        self.assertEqual(self.users(), 0)

    # --- the filename is resolved, not trusted ----------------------------------------------------------------
    def test_a_filename_that_climbs_out_of_the_backup_folder_is_refused(self):
        code = self.code()
        for name in ("..%2F..%2Fetc%2Fpasswd", "%2Fetc%2Fpasswd", "....%2F%2Fetc%2Fpasswd"):
            r = self.client.post(f"/api/setup/restore/{name}", json={"confirm": "x"}, headers={TOKEN_HEADER: code})
            self.assertIn(r.status_code, (400, 404), f"{name} answered {r.status_code}: {r.text}")
            self.assertNotIn("root:", r.text)

    def test_a_symlink_that_leaves_the_backup_folder_is_refused(self):
        code = self.code()
        outside = TMP / "outside.db"
        outside.write_bytes(b"SQLite format 3\x00" + b"\x00" * 64)
        link = Path(_dbm.BACKUP_DIR) / "escape.db"
        Path(_dbm.BACKUP_DIR).mkdir(parents=True, exist_ok=True)
        try:
            link.unlink(missing_ok=True)
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        try:
            r = self.client.post("/api/setup/restore/escape.db", json={"confirm": "escape.db"}, headers={TOKEN_HEADER: code})
            self.assertEqual(r.status_code, 404, r.text)
        finally:
            link.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
