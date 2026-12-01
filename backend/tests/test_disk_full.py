"""A full disk answers 507 with a plain message and writes nothing; reads keep working; writes work again once space is back.

Simulated with SQLite's max_page_count (the same SQLITE_FULL error a full disk raises), because a test cannot fill a disk."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_diskfull_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'df.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import errno  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, text  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.db_availability import is_database_unavailable, is_disk_full  # noqa: E402
from app.main import app  # noqa: E402
from app.models import LoginThrottle  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

CUSTOMER = {"name_en": "Disk Full Test", "phone": "01099999999", "address": "test street"}


class ClassifierTests(unittest.TestCase):
    def test_sqlite_and_postgres_and_os_errors_are_disk_full(self):
        self.assertTrue(is_disk_full(OperationalError("INSERT", {}, Exception("database or disk is full"))))
        pg = type("E", (Exception,), {"pgcode": "53100"})("could not extend file")
        self.assertTrue(is_disk_full(OperationalError("INSERT", {}, pg)))
        self.assertTrue(is_disk_full(OSError(errno.ENOSPC, "No space left on device")))

    def test_other_errors_are_not(self):
        self.assertFalse(is_disk_full(OperationalError("SELECT", {}, Exception("database is locked"))))
        self.assertFalse(is_disk_full(ValueError("x")))
        # and a full disk is not an outage to wait out
        self.assertFalse(is_database_unavailable(OperationalError("INSERT", {}, Exception("database or disk is full"))))


class DiskFullApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app, raise_server_exceptions=False)
        db = SessionLocal()
        db.query(LoginThrottle).delete()
        db.commit()
        db.close()
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _limit_pages(self, limit):
        """Every new connection gets a page limit; None lifts it."""
        for fn in list(getattr(self, "_listeners", [])):
            event.remove(engine, "connect", fn)
        self._listeners = []
        if limit is not None:
            def on_connect(dbapi_conn, _rec, n=limit):
                dbapi_conn.execute(f"PRAGMA max_page_count={n}")
            event.listen(engine, "connect", on_connect)
            self._listeners.append(on_connect)
        engine.dispose()

    def tearDown(self):
        self._limit_pages(None)

    def test_full_disk_answers_507_reads_survive_and_recovery_works(self):
        # a one-process run shares one database across modules: drop leftover free pages so the limit really bites
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.execute(text("VACUUM"))
            pages = c.execute(text("PRAGMA page_count")).scalar()
        self._limit_pages(pages)  # no room to grow by even one page
        # a write that needs a new page fails the way a full disk does: plain 507, no stack trace, no half record
        statuses = []
        for i in range(1500):
            body = dict(CUSTOMER, phone=f"0109{i:07d}", name_en=f"Disk Full Test {i}", notes="x" * 6000)
            r = self.client.post("/api/customers", json=body, headers=self.headers)
            statuses.append(r.status_code)
            if r.status_code != 200 and r.status_code != 201:
                self.assertEqual(r.status_code, 507, r.text)
                self.assertEqual(r.json()["code"], "disk_full")
                self.assertIn("Disk full", r.json()["detail"])
                self.assertNotIn("Traceback", r.text)
                self.assertNotIn("Retry-After", r.headers)
                break
        self.assertIn(507, statuses, "the page limit never produced a full-disk error")
        # reads still work while the disk is full
        self.assertEqual(self.client.get("/api/customers?limit=5", headers=self.headers).status_code, 200)
        self.assertEqual(self.client.get("/api/health").status_code, 200)
        # space is back: the same write succeeds
        self._limit_pages(None)
        r = self.client.post("/api/customers", json=dict(CUSTOMER, phone="01088888888"), headers=self.headers)
        self.assertIn(r.status_code, (200, 201), r.text)


if __name__ == "__main__":
    unittest.main()
