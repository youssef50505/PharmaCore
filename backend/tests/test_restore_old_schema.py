"""A snapshot taken by an older build must come back usable, not answer 500 to every request.

A backup from a previous version predates columns the running code reads. Restoring it used to swap the
file and leave it behind the code, so the very next request (login included) died on a missing column and
the pharmacy stayed locked out until someone ran the upgrade by hand.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_oldschema_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'oldschema.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.database as _dbm  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


SQLITE = engine.url.get_backend_name() == "sqlite"


@unittest.skipUnless(SQLITE, "drops a column with the sqlite3 module; the PostgreSQL restore path is covered by the migration drill")
class RestoreOldSchemaTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        for pat in ("pre_restore_safety_*", "pharmacore_backup_*", "pre_upgrade_*"):
            for f in _dbm.BACKUP_DIR.glob(pat):
                f.unlink(missing_ok=True)

    def _admin(self):
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_restoring_an_older_snapshot_leaves_a_working_app(self):
        headers = self._admin()
        r = self.client.post("/api/security/backup", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        name = r.json()["filename"]

        # Make the snapshot look like one from an older build: a column the running models read is gone, and
        # the copy carries no Alembic revision. Both are what an install the app created itself looks like
        # (the desktop build never stamps), and it is the only state the upgrade can repair: a copy stamped
        # at head with a column missing has nothing left to run, so it is reported, not silently "fixed".
        snap = _dbm.BACKUP_DIR / name
        self.assertTrue(snap.suffix == ".db", f"expected a plain snapshot, got {snap.name}")
        con = sqlite3.connect(snap)
        con.execute("ALTER TABLE users DROP COLUMN insured_salary")
        con.execute("DROP TABLE IF EXISTS alembic_version")
        con.commit()
        con.close()

        r = self.client.post(f"/api/security/restore/{name}", json={"confirm": name}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text[:400])
        body = r.json()
        self.assertFalse(body["schema_needs_upgrade"], body)
        self.assertTrue(body.get("schema_upgraded"), body)

        # The owner must be able to sign in again right away (before the fix: 500, no such column users.insured_salary).
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text[:400])
        r = self.client.get("/api/users", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
        self.assertEqual(r.status_code, 200, r.text[:400])


    def test_a_failed_upgrade_answers_with_a_code_not_the_exception_text(self):
        """The restore answer goes to a browser: it must never carry the exception or the migration output."""
        headers = self._admin()
        r = self.client.post("/api/security/backup", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        name = r.json()["filename"]
        with mock.patch("app.modules.platform.restore_service._schema_behind", return_value=True), \
                mock.patch("app.modules.platform.safe_upgrade.run",
                           side_effect=RuntimeError("boom /etc/pharmacore/secret.db sql=select * from users")):
            r = self.client.post(f"/api/security/restore/{name}", json={"confirm": name}, headers=headers)
        self.assertEqual(r.status_code, 200, r.text[:400])
        body = r.json()
        self.assertFalse(body["schema_upgraded"])
        self.assertEqual(body["schema_note"], "upgrade_failed")
        answer = json.dumps(body)
        self.assertNotIn("boom", answer)
        self.assertNotIn("secret.db", answer)
        self.assertNotIn("select *", answer)
        from app.core import security as _sec
        _sec.clear_failed_logins("login:admin")
        r = self.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        self.assertEqual(r.status_code, 200, r.text[:300])


if __name__ == "__main__":
    unittest.main()
