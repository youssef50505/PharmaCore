"""Setup answers to the machine it runs on and to nobody else (#1868).

Between the process starting and the first account existing there is no identity to check, so `POST /api/setup/*` was
open to whoever could reach the port: on a LAN server, anyone inside that window could upload a database and replace
the shop's data. The routes now refuse a client that is not the local machine, which is where the wizard actually runs.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_setuplocal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'setuplocal.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402


class SetupIsLocalOnlyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_remote_client_cannot_read_the_setup_state(self):
        remote = TestClient(app, client=("10.20.30.40", 51234), raise_server_exceptions=False)
        r = remote.get("/api/setup/state")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("setup_local_only", r.text)

    def test_a_remote_client_cannot_start_the_setup(self):
        remote = TestClient(app, client=("10.20.30.40", 51234), raise_server_exceptions=False)
        r = remote.post("/api/setup/bootstrap", json={})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("setup_local_only", r.text)

    def test_a_remote_client_cannot_upload_a_restore_file(self):
        remote = TestClient(app, client=("10.20.30.40", 51234), raise_server_exceptions=False)
        r = remote.post("/api/setup/restore-upload", files={"file": ("backup.db", b"x", "application/octet-stream")})
        self.assertEqual(r.status_code, 403, r.text)
        self.assertIn("setup_local_only", r.text)

    def test_the_local_client_still_reaches_setup(self):
        local = TestClient(app, client=("127.0.0.1", 51234), raise_server_exceptions=False)
        r = local.get("/api/setup/state")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("needs_setup", r.json())


if __name__ == "__main__":
    unittest.main()
