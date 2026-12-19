"""Diagnostics inbox receiver: admin-only, off by default (404), strict shape validation, bounded inbox.

Pins the #1977 contract: `PHARMACORE_DIAGNOSTICS_INBOX_DIR` enables the receiver, it is not the gate. An
anonymous or non-admin upload is refused before anything is written; a signed-in admin still gets 404
while the receiver is off. When on, valid bundles are stored under unique names and the inbox keeps at
most INBOX_MAX_FILES files / INBOX_MAX_TOTAL_BYTES, removing the oldest bundles first.
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_diaginbox_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'diag.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform import system_status_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BUNDLE = {"versions": {"app": "2.0.3"}, "config": {"flags": {}}, "database": {"dialect": "sqlite"}}


class DiagnosticsInboxTests(unittest.TestCase):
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
        cls.admin = cls.login("admin", "admin123")
        cls.cashier = cls.login("cashier", "cash123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def login(cls, username, password):
        r = cls.client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def setUp(self):
        os.environ.pop("PHARMACORE_DIAGNOSTICS_INBOX_DIR", None)
        self.inbox = TMP / "inbox"
        self._clear_inbox()

    def tearDown(self):
        os.environ.pop("PHARMACORE_DIAGNOSTICS_INBOX_DIR", None)
        self._clear_inbox()

    def _clear_inbox(self):
        shutil.rmtree(self.inbox, ignore_errors=True)

    def _old_bundles(self, count, size=2):
        self.inbox.mkdir(parents=True, exist_ok=True)
        for i in range(count):
            (self.inbox / f"pharmacore-diagnostics-20000101-000000-{i:06d}.json").write_bytes(b"{}"[:size])

    def test_off_by_default_answers_404_to_an_admin_and_creates_nothing(self):
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.admin)
        self.assertEqual(r.status_code, 404)
        self.assertFalse(self.inbox.exists())

    def test_anonymous_and_non_admin_uploads_are_refused_even_when_enabled(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        anon = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE))
        self.assertEqual(anon.status_code, 401, anon.text)
        non_admin = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.cashier)
        self.assertEqual(non_admin.status_code, 403, non_admin.text)
        self.assertEqual(non_admin.json().get("code"), "role_forbidden", non_admin.text)
        self.assertFalse(self.inbox.exists() and list(self.inbox.glob("*")), "a refused upload must write nothing")

    def test_rejects_non_bundle_json(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        for bad in ({"hello": "world"}, ["a", "list"], "text"):
            r = self.client.post("/api/diagnostics/inbox", content=json.dumps(bad), headers=self.admin)
            self.assertEqual(r.status_code, 400, bad)
        self.assertFalse(list(self.inbox.glob("*")))

    def test_rejects_broken_json(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        r = self.client.post("/api/diagnostics/inbox", content=b"{not json", headers=self.admin)
        self.assertEqual(r.status_code, 400)

    def test_stores_a_valid_bundle_verbatim(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["ok"])
        stored = list(self.inbox.glob("pharmacore-diagnostics-*.json"))
        self.assertEqual(len(stored), 1)
        self.assertEqual(json.loads(stored[0].read_text()), BUNDLE)

    def test_two_uploads_get_two_files_even_when_the_clock_stands_still(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        a = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.admin)
        b = self.client.post("/api/diagnostics/inbox", content=json.dumps(dict(BUNDLE, versions={"app": "2.0.4"})),
                             headers=self.admin)
        self.assertEqual((a.status_code, b.status_code), (200, 200))
        self.assertNotEqual(a.json()["received"], b.json()["received"], "two uploads must not overwrite each other")
        self.assertEqual(len(list(self.inbox.glob("pharmacore-diagnostics-*.json"))), 2)

    def test_rejects_oversized_body(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        big = dict(BUNDLE, pad="x" * (6 * 1024 * 1024))
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(big), headers=self.admin)
        self.assertEqual(r.status_code, 413)

    def test_inbox_keeps_only_the_newest_files_when_the_count_cap_is_hit(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        self._old_bundles(system_status_service.INBOX_MAX_FILES + 2)
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        kept = sorted(p.name for p in self.inbox.glob("pharmacore-diagnostics-*.json"))
        self.assertEqual(len(kept), system_status_service.INBOX_MAX_FILES)
        self.assertIn(r.json()["received"], kept)
        # the three oldest bundles were removed; the fourth-oldest is now the first kept
        self.assertEqual(kept[0], "pharmacore-diagnostics-20000101-000000-000003.json")

    def test_inbox_removes_oldest_files_when_the_total_size_cap_is_hit(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        self.inbox.mkdir(parents=True, exist_ok=True)
        for i in range(4):
            (self.inbox / f"pharmacore-diagnostics-20000101-000000-{i:06d}.json").write_bytes(b"x" * 1000)
        note = self.inbox / "keep-me.txt"
        note.write_bytes(b"not a bundle")
        with mock.patch.object(system_status_service, "INBOX_MAX_TOTAL_BYTES", 2500):
            r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        kept = sorted(p.name for p in self.inbox.glob("pharmacore-diagnostics-*.json"))
        # 4 older 1000-byte files + the new bundle is over 2500, so the two oldest were removed
        self.assertEqual(len(kept), 3, kept)
        self.assertIn(r.json()["received"], kept)
        self.assertEqual(kept[0], "pharmacore-diagnostics-20000101-000000-000002.json")
        self.assertTrue(note.exists(), "pruning must only touch diagnostics bundles")

    def test_pruning_leaves_the_inbox_alone_when_under_the_caps(self):
        os.environ["PHARMACORE_DIAGNOSTICS_INBOX_DIR"] = str(self.inbox)
        self._old_bundles(2)
        note = self.inbox / "keep-me.txt"
        note.write_bytes(b"not a bundle")
        r = self.client.post("/api/diagnostics/inbox", content=json.dumps(BUNDLE), headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        kept = sorted(p.name for p in self.inbox.glob("pharmacore-diagnostics-*.json"))
        self.assertEqual(len(kept), 3, kept)
        self.assertEqual(kept[:2], ["pharmacore-diagnostics-20000101-000000-000000.json",
                                    "pharmacore-diagnostics-20000101-000000-000001.json"])
        self.assertTrue(note.exists())


if __name__ == "__main__":
    unittest.main()
