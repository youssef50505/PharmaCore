"""Diagnostics inbox receiver: off by default (404), strict shape validation, stores valid bundles."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_diaginbox_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'diag.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

BUNDLE = {"versions": {"app": "2.0.3"}, "config": {"flags": {}}, "database": {"dialect": "sqlite"}}


class DiagnosticsInboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        os.environ.pop("PHARMACORE_DIAGNOSTICS_INBOX_DIR", None)
        self.inbox = TMP / "inbox"

    def tearDown(self):
        os.environ.pop("PHARMACORE_DIAGNOSTICS_INBOX_DIR", None)
        if self.inbox.is_dir():
            for p in self.inbox.glob("*"):
                p.unlink()

    def test_off_by_default_404_and_creates_nothing(self):
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE))
        self.assertEqual(r.status_code, 404)
        self.assertFalse(self.inbox.exists())

    def test_rejects_non_bundle_json(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        for bad in ({"hello": "world"}, ["a", "list"], "text"):
            r = self.client.post("/api/diagnostics/inbox", content=json.dumps(bad))
            self.assertEqual(r.status_code, 400, bad)
        self.assertFalse(list(self.inbox.glob("*")))

    def test_rejects_broken_json(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        r = self.client.post("/api/diagnostics/inbox", content=b"{not json")
        self.assertEqual(r.status_code, 400)

    def test_stores_a_valid_bundle_verbatim(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        stored = list(self.inbox.glob("pharmacore-diagnostics-*.json"))
        self.assertEqual(len(stored), 1)
        self.assertEqual(json.loads(stored[0].read_text()), BUNDLE)

    def test_rejects_oversized_body(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        big = dict(BUNDLE, pad="x" * (6 * 1024 * 1024))
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(big))
        self.assertEqual(r.status_code, 413)


if __name__ == "__main__":
    unittest.main()
