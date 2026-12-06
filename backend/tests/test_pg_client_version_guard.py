"""A backup refuses a pg_dump of the wrong major version, and refuses before it writes anything.

The app runs whichever `pg_dump`/`pg_restore` are on `PATH`. When that client is not the server's major version,
`pg_dump` refuses the server, so `POST /api/security/backup` answers 500 and a branch purge answers 500
`branch_delete_backup_failed` and deletes nothing. Both fail closed, so the app keeps serving while it has no
backups and cannot purge, and nobody finds out until a restore is needed.

`backups.require_matching_pg_client()` reads both versions and refuses with 400 `pg_client_version_mismatch`,
naming the client and the server and what to install. It is called at the top of `create_backup_file`,
`pg_dump_to` and `pg_restore_from`, before any file is written.

The placement is the point, so the test proves it: with the versions mismatched, `pg_dump_to` must never be
called, and the branch purge must refuse with the version code rather than the generic backup failure, leaving
the branch in place.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pg_version_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pg_version.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform import backups  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PgClientVersionGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def versions(self, client_major, server_major):
        """Pretend the server is PostgreSQL and the two versions read as given."""
        return mock.patch.multiple(
            backups,
            IS_SQLITE=False,
            pg_client_major=lambda: client_major,
            pg_server_major=lambda: server_major,
        )

    # --- the comparison, both directions -----------------------------------
    def test_a_younger_client_is_refused(self):
        with self.versions(14, 16):
            with self.assertRaises(ApiError) as ctx:
                backups.require_matching_pg_client()
        self.assertEqual(ctx.exception.code, "pg_client_version_mismatch")
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("14", ctx.exception.detail)
        self.assertIn("16", ctx.exception.detail)

    def test_a_newer_client_is_allowed(self):
        """A maintained host runs a newer client than the server image, and pg_dump dumps an older server fine.
        Refusing that blocked every backup on a healthy machine, which the CI postgres smoke flow caught."""
        with self.versions(18, 16):
            backups.require_matching_pg_client()  # must not raise

    def test_a_matching_client_is_allowed(self):
        with self.versions(16, 16):
            backups.require_matching_pg_client()  # must not raise

    def test_a_version_that_cannot_be_read_does_not_block_a_backup(self):
        with self.versions(None, 16):
            backups.require_matching_pg_client()
        with self.versions(16, None):
            backups.require_matching_pg_client()

    # --- the placement -----------------------------------------------------
    def test_the_refusal_comes_before_the_dump_starts(self):
        dumped = []
        with self.versions(14, 16), mock.patch.object(backups, "pg_dump_to", lambda dest: dumped.append(dest)):
            with self.assertRaises(ApiError) as ctx:
                backups.create_backup_file()
        self.assertEqual(ctx.exception.code, "pg_client_version_mismatch")
        self.assertEqual(dumped, [], "the guard must refuse before pg_dump runs, or the snapshot is already gone")

    def test_the_branch_purge_refuses_with_the_version_code_and_deletes_nothing(self):
        branches = self.c.get("/api/branches", headers=self.h).json()
        # a branch with nobody assigned to it is the only one the purge can reach at all
        staff_branches = {u["branch_id"] for u in self.c.get("/api/users", headers=self.h).json()}
        spare = [b for b in branches if b["id"] not in staff_branches and not b.get("is_main")]
        self.assertTrue(spare, "the seed needs a branch with no staff for this test")
        branch = spare[0]
        with self.versions(14, 16):
            r = self.c.delete(f"/api/branches/{branch['id']}", headers=self.h,
                              params={"confirm": branch["name_en"]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("pg_client_version_mismatch", r.text)
        still_there = [b["id"] for b in self.c.get("/api/branches", headers=self.h).json()]
        self.assertIn(branch["id"], still_there, "a refused purge must leave the branch in place")


if __name__ == "__main__":
    unittest.main()
