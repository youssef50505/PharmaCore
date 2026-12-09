"""`GET /api/notifications` is a read, and an unread alert exists once in the database (#2423).

The bell used to run the alert scan before it answered, so a GET wrote rows: a retried or prefetched GET created
alerts, a read replica could not serve the route at all, and two workers reading the same bell stored every alert
once each - which the dashboard counter and the exported report then printed twice, because both read those rows.

These tests pin the two halves of the fix: the GET writes nothing (row count and timestamps identical before and
after, and the scan's own side effect does not happen on a read), and the unread row is unique in the database, so
two workers racing cannot both store the same alert. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_notif_read_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'notif.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Notification  # noqa: E402
from app.modules.platform import alerts  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class NotificationsGetIsReadOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Notification).delete()
            db.add(Notification(title_en="Existing", title_ar="موجود", message_en="m", message_ar="م",
                                category="system", severity="info"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows(self):
        db = SessionLocal()
        try:
            return [(n.id, n.title_en, n.is_read, n.created_at.isoformat()) for n in
                    db.query(Notification).order_by(Notification.id).all()]
        finally:
            db.close()

    def test_reading_the_bell_writes_nothing(self):
        """The rows the scan would have created are exactly what must not appear on a read."""
        before = self.rows()
        for url in ("/api/notifications", "/api/notifications?unread_only=true",
                    "/api/notifications?category=low_stock"):
            self.assertEqual(self.c.get(url, headers=self.h).status_code, 200, url)
        self.assertEqual(self.rows(), before, "the GET wrote to the database")

    def test_reading_the_bell_does_not_run_the_scan(self):
        """Pinned at the seam rather than through the row count: the scan itself must not be called at all."""
        with mock.patch.object(alerts, "scan_alerts", side_effect=AssertionError("the GET ran the scan")):
            self.assertEqual(self.c.get("/api/notifications", headers=self.h).status_code, 200)

    def test_the_scan_still_runs_and_still_creates_the_alerts(self):
        """The rules did not stop firing: they moved to their own tick and to the explicit POST."""
        out = self.c.post("/api/notifications/scan", headers=self.h).json()
        self.assertEqual(out["status"], "ok")
        titles = {n["title_en"] for n in self.c.get("/api/notifications", headers=self.h).json()}
        self.assertIn("Existing", titles)
        db = SessionLocal()
        try:
            self.assertGreater(db.query(Notification).count(), 1, "the scan created nothing on a shop with low stock")
        finally:
            db.close()

    def test_two_identical_unread_alerts_cannot_both_be_stored(self):
        """The index the service now relies on: the second unread row of the same alert is refused by the database."""
        db = SessionLocal()
        try:
            first = Notification(title_en="Race", title_ar="سباق", message_en="m", message_ar="م",
                                 category="low_stock", severity="warning")
            db.add(first)
            db.commit()
            db.add(Notification(title_en="Race", title_ar="سباق", message_en="m2", message_ar="م2",
                                category="low_stock", severity="warning"))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()
            self.assertEqual(db.query(Notification).filter(Notification.title_en == "Race").count(), 1)
        finally:
            db.close()

    def test_a_read_alert_may_be_raised_again(self):
        """The predicate covers unread rows only: a scan may raise the same alert again after the owner read it."""
        db = SessionLocal()
        try:
            db.add(Notification(title_en="Again", title_ar="تاني", message_en="m", message_ar="م",
                                category="low_stock", severity="warning", is_read=True))
            db.add(Notification(title_en="Again", title_ar="تاني", message_en="m", message_ar="م",
                                category="low_stock", severity="warning"))
            db.commit()
            self.assertEqual(db.query(Notification).filter(Notification.title_en == "Again").count(), 2)
        finally:
            db.close()

    def test_the_losing_worker_of_a_race_keeps_the_alert_it_found(self):
        """The race itself: the SELECT misses (the other worker has not committed when we look) and the INSERT hits the
        index. The loser must not raise, must not store a second row, and must refresh the row the winner wrote."""
        db = SessionLocal()
        try:
            db.add(Notification(title_en="Lost race", title_ar="سباق", message_en="old", message_ar="قديم",
                                category="low_stock", severity="warning"))
            db.flush()
            real = alerts._find_alert(db, category="low_stock", title_en="Lost race", branch_id=None, once=False)
            empty = db.query(Notification).filter(Notification.id == -1)
            with mock.patch.object(alerts, "_find_alert", side_effect=[empty, real]):
                created = alerts._upsert(
                    db, category="low_stock", title_en="Lost race", title_ar="سباق",
                    message_en="new", message_ar="جديد", severity="critical", branch_id=None,
                )
            self.assertFalse(created, "the loser reported a new alert")
            db.commit()
            rows = db.query(Notification).filter(Notification.title_en == "Lost race").all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].message_en, "new", "the row the winner wrote was not refreshed")
            self.assertEqual(rows[0].severity, "critical")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
