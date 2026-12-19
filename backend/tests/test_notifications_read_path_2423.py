"""#2423 - reading the bell does not write, and two workers scanning at once write one alert, not two.

`GET /api/notifications` called `scan_if_due`, so a read produced rows. Two consequences, both measured in the issue:
the unread badge on the dashboard counted a number the shop had not earned (4 after the seed, 9 after one screen
looked at the bell), and two workers scanning the same alert wrote the row twice - `_upsert` was a SELECT and then an
INSERT with no unique index behind it, so both readers saw nothing and both wrote.

The scan still runs on its own route (`POST /api/notifications/scan`) and on the schedule; what is gone is a GET that
writes. The unread alert is now unique in the database, so a second worker's insert is ignored instead of duplicated.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_notif2423_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'n.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Query  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Notification  # noqa: E402
from app.modules.platform import alerts  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


KEY = dict(category="low_stock", title_en="Low stock alert: Round Two", title_ar="تنبيه نواقص: الجولة التانية",
           message_en="3 medicines at or below minimum stock.", message_ar="3 أصناف وصلت للحد الأدنى.",
           severity="warning", branch_id=1)


class NotificationReadPathTests(unittest.TestCase):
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
        cls.admin = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def count(self) -> int:
        db = SessionLocal()
        try:
            return db.query(Notification).count()
        finally:
            db.close()

    def test_reading_the_bell_writes_nothing(self):
        before = self.count()
        r = self.c.get("/api/notifications", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.count(), before, "a GET must not create notifications")
        self.c.get("/api/notifications?unread_only=true", headers=self.admin)
        self.assertEqual(self.count(), before, "a second read must not create notifications either")

    def test_the_scan_still_runs_when_it_is_asked_to(self):
        before = self.count()
        r = self.c.post("/api/notifications/scan", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreaterEqual(self.count(), before, "the explicit scan route still scans")

    def test_a_second_worker_writing_the_same_unread_alert_adds_no_row(self):
        """The race the index closes: worker 2 read the table before worker 1 committed, so its SELECT saw nothing."""
        mine = {**KEY, "title_en": "Low stock alert: Race Lane"}
        db = SessionLocal()
        try:
            self.assertTrue(alerts._upsert(db, **mine))
            db.commit()
        finally:
            db.close()
        seen = self.count()

        real_first = Query.first
        calls = {"n": 0}

        def stale_first(self):  # worker 2's read, taken before worker 1's insert was visible
            calls["n"] += 1
            return None if calls["n"] == 1 else real_first(self)

        db2 = SessionLocal()
        try:
            Query.first = stale_first
            try:
                added = alerts._upsert(db2, **mine)  # must not raise, and must not write a second row
                db2.commit()
            finally:
                Query.first = real_first
        finally:
            db2.close()
        self.assertFalse(added, "the duplicate write must report that it added nothing")
        self.assertEqual(self.count(), seen, "one unread alert per (branch, dedupe_key), enforced by the database")

    def test_the_database_refuses_a_second_unread_row_for_the_same_alert(self):
        # `is_read` is a real boolean on postgres and 0/1 on sqlite: the literal follows the dialect
        db = SessionLocal()
        false = "false" if db.get_bind().dialect.name == "postgresql" else "0"
        sql = ("INSERT INTO notifications (title_en, title_ar, message_en, message_ar, category, severity,"
               f" is_read, branch_id, dedupe_key) VALUES ('Dup', 'د', 'm', 'م', 'expiry', 'warning', {false}, 2, 'dup:1')")
        try:
            db.execute(text(sql))
            db.commit()
            with self.assertRaises(Exception):
                db.execute(text(sql))
                db.commit()
        finally:
            db.rollback()
            db.close()

    def test_two_accounts_are_two_rows(self):
        """The key is per account: a failed login for one account must not swallow the note about another."""
        db = SessionLocal()
        try:
            self.assertTrue(alerts._upsert(
                db, category="security", branch_id=None, severity="warning", dedupe_key="login_failed:first",
                title_en="Failed Login Attempt", title_ar="محاولة تسجيل دخول فاشلة",
                message_en="first", message_ar="أول"))
            self.assertTrue(alerts._upsert(
                db, category="security", branch_id=None, severity="warning", dedupe_key="login_failed:second",
                title_en="Failed Login Attempt", title_ar="محاولة تسجيل دخول فاشلة",
                message_en="second", message_ar="تاني"))
            db.commit()
            rows = (db.query(Notification)
                    .filter(Notification.dedupe_key.in_(["login_failed:first", "login_failed:second"])).count())
            self.assertEqual(2, rows, "two accounts, two unread rows")
            self.assertFalse(alerts._upsert(
                db, category="security", branch_id=None, severity="warning", dedupe_key="login_failed:first",
                title_en="Failed Login Attempt", title_ar="محاولة تسجيل دخول فاشلة",
                message_en="first again", message_ar="أول تاني"), "the same account twice is still one row")
            db.commit()
        finally:
            db.close()

    def test_a_read_alert_can_come_back(self):
        """The index is on unread rows only: an alert that was read and is still true must be raised again."""
        db = SessionLocal()
        try:
            alerts._upsert(db, **KEY)
            db.commit()
            row = db.query(Notification).filter(Notification.title_en == KEY["title_en"]).first()
            row.is_read = True
            db.commit()
            self.assertTrue(alerts._upsert(db, **KEY), "a read alert that is still true is raised again")
            db.commit()
        finally:
            db.close()
