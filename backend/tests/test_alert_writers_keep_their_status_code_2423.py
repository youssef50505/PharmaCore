"""A repeated notification must not turn a refusal into a 409 (#2423).

The unread rule alert is unique in the database (`uq_notifications_unread_alert`). A writer that inserted it plainly
raised IntegrityError, the error handler answered 409 conflict_concurrent_change, and a wrong password came back as
"another request changed this at the same time" instead of 401 - on the path a locked-out pharmacy walks through.
Every writer now goes through `notification_write.insert_notification_once`, so the caller keeps its own answer, and
the index still covers the alert-rule categories that the scan writes. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alert_writers_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'writers.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Notification  # noqa: E402
from app.modules.platform.notification_write import insert_notification_once  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AlertWritersKeepTheirStatusCode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Notification).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def notes(self, title):
        db = SessionLocal()
        try:
            return db.query(Notification).filter(Notification.title_en == title).all()
        finally:
            db.close()

    def test_two_wrong_passwords_answer_401_and_leave_one_alert_each(self):
        for uname in ("ghost-a", "ghost-b"):
            for _ in range(2):
                r = self.c.post("/api/auth/login", json={"username": uname, "password": "nope"})
                self.assertEqual(r.status_code, 401, r.text)
        notes = self.notes("Failed Login Attempt")
        self.assertEqual(len(notes), 2, "one unread alert per username: the second person must not be hidden")
        self.assertTrue(all(n.category == "security" for n in notes))

    def test_a_repeated_rule_alert_is_a_no_op_and_never_an_error(self):
        values = dict(title_en="Low Stock: repeat", title_ar="نقص مخزون", message_en="m", message_ar="م",
                      category="low_stock", severity="warning", branch_id=None)
        db = SessionLocal()
        try:
            self.assertTrue(insert_notification_once(db, values))
            self.assertFalse(insert_notification_once(db, values), "the second writer stores nothing and does not raise")
            db.commit()
            self.assertEqual(db.query(Notification).filter(Notification.title_en == "Low Stock: repeat").count(), 1)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
