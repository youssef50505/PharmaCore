"""Failed-login notifications are deduplicated per username and capped per window."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lfn_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lfn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Notification  # noqa: E402
from app.modules.auth.api import auth_api as core  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import security as sec  # noqa: E402


def count_notes(like=None):
    db = SessionLocal()
    try:
        q = db.query(Notification).filter(Notification.title_en == "Failed Login Attempt")
        if like:
            q = q.filter(Notification.message_en.like(f"%'{like}'%"))
        return q.count()
    finally:
        db.close()


class LoginFailureNoteTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Notification).filter(Notification.title_en == "Failed Login Attempt").delete()
            db.commit()
        finally:
            db.close()

    def test_same_username_gets_one_notification(self):
        sec.clear_failed_logins("login:ghost1")
        for _ in range(4):
            self.assertEqual(self.c.post("/api/auth/login", json={"username": "ghost1", "password": "x"}).status_code, 401)
        self.assertEqual(count_notes("ghost1"), 1)
        db = SessionLocal()
        try:
            n = db.query(AuditLog).filter(AuditLog.action == "LOGIN_FAILED", AuditLog.details.like("%ghost1%")).count()
        finally:
            db.close()
        self.assertEqual(n, 4, "every failure must still be audited")
        sec.clear_failed_logins("login:ghost1")

    def test_many_usernames_are_capped(self):
        before = count_notes()
        self.assertEqual(before, 0)
        for i in range(core.FAILED_LOGIN_NOTE_CAP + 15):
            name = f"spray{i}"
            self.c.post("/api/auth/login", json={"username": name, "password": "x"})
            sec.clear_failed_logins(f"login:{name}")
        self.assertLessEqual(count_notes(), core.FAILED_LOGIN_NOTE_CAP)
        self.assertGreater(count_notes(), before)


if __name__ == "__main__":
    unittest.main()
