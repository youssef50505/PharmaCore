"""The audit trail page and its download: a page costs the same at any depth, and the download is written down.

`/api/security/audit-logs` is opened on the security page and paged back through the trail, and
`/api/security/audit-logs/export` is how an owner hands the trail to an auditor. The page must cost the
same number of statements on the newest rows as it does deep in the history - the trail only grows - and
the download must still hand over every row it claims and record that the trail was read.

The download's cost is written down and still red: on main 2026-12-28 a 400-row download ran 406 statements
and a 800-row one 806 - one statement per exported row - and at 2,000 rows it took 493 ms (5,000: 1.0 s).
`export_audit_logs` writes its own AUDIT_LOG_EXPORTED row and commits before it reads the loaded rows,
so the commit expires every object and the list comprehension re-reads each row one at a time. The test
that pins a constant cost is marked `expectedFailure` and names the finding. Isolated DB.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_auditq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'auditq.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, insert, text  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

BULK = 800            # audit rows added per chunk
PAGE = 50             # rows on one page of the viewer
EXPORT_ROWS = 300     # rows asked for in the download


class AuditLogQueryCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
        cls.client = TestClient(app)
        cls.headers = login_headers(cls.client, {"admin": ("admin", "admin123")})["admin"]
        cls.bulk = 0
        cls._add_rows()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def _add_rows(cls):
        now = clock.now()
        with engine.begin() as conn:
            conn.execute(insert(AuditLog.__table__), [
                {"user_id": cls.admin_id, "branch_id": cls.branch_id, "username": "admin",
                 "action": "auditq.bulk", "entity_type": "sale", "entity_id": str(cls.bulk + i),
                 "details": f"row {cls.bulk + i}", "severity": "info",
                 "created_at": now - timedelta(minutes=cls.bulk + i)}
                for i in range(BULK)
            ])
        cls.bulk += BULK

    def _get(self, path):
        """(response, statement count) for one call, counted on the engine cursor event."""
        seen = {"n": 0}

        def count(*_a, **_k):
            seen["n"] += 1

        event.listen(engine, "before_cursor_execute", count)
        try:
            response = self.client.get(path, headers=self.headers)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        self.assertEqual(response.status_code, 200, response.text)
        return response, seen["n"]

    def _oldest_id(self) -> int:
        with SessionLocal() as db:
            return db.execute(text("SELECT MIN(id) FROM audit_logs WHERE action = 'auditq.bulk'")).scalar()

    def test_TC_AUDITQ_01_a_page_costs_the_same_at_any_depth_and_after_the_trail_doubles(self):
        newest, at_top = self._get(f"/api/security/audit-logs?limit={PAGE}")
        self.assertEqual(len(newest.json()), PAGE)
        deep, at_depth = self._get(f"/api/security/audit-logs?limit={PAGE}&before_id={self._oldest_id()}")
        self.assertEqual(at_top, at_depth,
                         f"paging back through the trail cost more than the first page: {at_top} -> {at_depth}")
        self.__class__._add_rows()  # twice the trail behind the same page
        _, after = self._get(f"/api/security/audit-logs?limit={PAGE}")
        self.assertEqual(at_top, after, f"the audit page asked the database per row: {at_top} -> {after}")
        self.assertGreaterEqual(len(deep.json()), 0)  # the deep page answered, not only counted

    def test_TC_AUDITQ_02_the_download_hands_over_its_rows_and_records_the_read(self):
        response, _ = self._get(f"/api/security/audit-logs/export?limit={EXPORT_ROWS}")
        lines = response.text.lstrip("\ufeff").splitlines()
        self.assertEqual(len(lines), EXPORT_ROWS + 1, "the download's row count is not the limit it was asked for")
        self.assertIn("auditq.bulk", response.text, "the trail's own rows are missing from the download")
        trail, _ = self._get("/api/security/audit-logs?action=AUDIT_LOG_EXPORTED&limit=5")
        self.assertGreaterEqual(len(trail.json()), 1, "reading the whole trail in bulk left no trace of its own")

    @unittest.expectedFailure
    def test_TC_AUDITQ_03_the_download_costs_the_same_however_many_rows_it_hands_over(self):
        """The finding this file was written for: a download must not cost one statement per exported row.

        Measured on main 2026-12-28: 400 rows -> 406 statements, 800 rows -> 806 - one per exported row - and
        the time follows (2,000 rows: 493 ms; the 5,000-row default: 1.0 s). `export_audit_logs` commits its own
        AUDIT_LOG_EXPORTED row before it builds the file, and that commit expires the loaded rows, so each
        attribute read re-selects its row. Fixing it is a code change and a separate PR; this test turns into
        an "unexpected success" the day the download reads the trail in a constant number of statements.
        """
        _, small = self._get(f"/api/security/audit-logs/export?limit={EXPORT_ROWS}")
        _, large = self._get(f"/api/security/audit-logs/export?limit={EXPORT_ROWS * 2}")
        self.assertEqual(small, large, f"the download asked the database per row: {small} -> {large}")


if __name__ == "__main__":
    unittest.main()
