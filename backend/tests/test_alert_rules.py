"""Alert rules: low stock, expiry, overdue payables, shift cash difference, settings switches, visibility."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_alerts_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'alerts.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the seed only runs with demo data on; conftest sets it for pytest, not for unittest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.modules.platform.alerts import scan_alerts  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Notification, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "pharmacist": ("pharmacist", "pharma123")}


class AlertRuleTests(unittest.TestCase):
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
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def scan(self):
        db = SessionLocal()
        try:
            return scan_alerts(db)
        finally:
            db.close()

    def notes(self, category):
        db = SessionLocal()
        try:
            return db.query(Notification).filter(Notification.category == category).all()
        finally:
            db.close()

    def add_shift(self, diff, reason=""):
        db = SessionLocal()
        try:
            b = db.query(Branch).first()
            u = db.query(User).first()
            sh = Shift(branch_id=b.id, opened_by=u.id, closed_by=u.id, closed_at=clock.now(), status="closed",
                       expected_cash=400.0, counted_cash=400.0 + diff, difference=diff, difference_reason=reason)
            db.add(sh)
            db.commit()
            return sh.id
        finally:
            db.close()

    def set_setting(self, **kv):
        r = self.c.put("/api/settings", json={"settings": kv}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)

    def test_stock_and_expiry_alerts_do_not_repeat(self):
        self.scan()
        first = len(self.notes("low_stock")) + len(self.notes("expiry"))
        self.assertGreater(first, 0)
        self.scan()
        self.scan()
        self.assertEqual(first, len(self.notes("low_stock")) + len(self.notes("expiry")))
        for n in self.notes("low_stock") + self.notes("expiry"):
            self.assertTrue(n.title_ar and n.message_ar)
            self.assertIsNotNone(n.branch_id)

    def test_shift_difference_alert_once_with_amount(self):
        sid = self.add_shift(-25.5, "wrong change")
        self.scan()
        mine = [n for n in self.notes("shift_difference") if f"#{sid} " in n.title_en]
        self.assertEqual(len(mine), 1)
        self.assertIn("25.50", mine[0].title_en)
        self.assertEqual(mine[0].severity, "critical")
        self.assertIn("wrong change", mine[0].message_en)
        # reading it and scanning again must not bring it back
        db = SessionLocal()
        db.query(Notification).filter(Notification.id == mine[0].id).update({"is_read": True})
        db.commit()
        db.close()
        self.scan()
        self.assertEqual(len([n for n in self.notes("shift_difference") if f"#{sid} " in n.title_en]), 1)

    def test_overage_is_a_warning_and_small_difference_is_ignored(self):
        over = self.add_shift(12.0)
        tiny = self.add_shift(0.5)
        self.scan()
        titles = {n.title_en: n for n in self.notes("shift_difference")}
        self.assertEqual([t for t in titles if f"#{over} " in t and "overage" in t][0] in titles, True)
        self.assertEqual(next(n for t, n in titles.items() if f"#{over} " in t).severity, "warning")
        self.assertFalse([t for t in titles if f"#{tiny} " in t])

    def test_rule_can_be_switched_off(self):
        self.set_setting(alert_shift_difference="0")
        sid = self.add_shift(-90)
        self.scan()
        self.assertFalse([n for n in self.notes("shift_difference") if f"#{sid} " in n.title_en])
        self.set_setting(alert_shift_difference="1")
        self.scan()
        self.assertTrue([n for n in self.notes("shift_difference") if f"#{sid} " in n.title_en])

    def test_payables_alert_matches_aging(self):
        aging = self.c.get("/api/purchases/payables-aging", headers=self.h["admin"]).json()
        self.scan()
        notes = [n for n in self.notes("payables_overdue")]
        if aging["overdue_total"] > 0:
            self.assertTrue(notes)
        self.scan()
        self.assertEqual(len(notes), len(self.notes("payables_overdue")))

    def test_visibility_and_scan_endpoint(self):
        db = SessionLocal()
        db.add(Notification(title_en="SecX", title_ar="x", message_en="m", message_ar="m", category="security", severity="warning"))
        db.commit()
        sec_id = db.query(Notification).filter(Notification.title_en == "SecX").first().id
        db.close()
        admin_titles = [n["title_en"] for n in self.c.get("/api/notifications", headers=self.h["admin"]).json()]
        cashier_titles = [n["title_en"] for n in self.c.get("/api/notifications", headers=self.h["cashier"]).json()]
        self.assertIn("SecX", admin_titles)
        self.assertNotIn("SecX", cashier_titles)
        self.c.post(f"/api/notifications/{sec_id}/read", headers=self.h["cashier"])
        self.c.post("/api/notifications/read-all", headers=self.h["cashier"])
        unread_admin = [n for n in self.c.get("/api/notifications?unread_only=true", headers=self.h["admin"]).json() if n["title_en"] == "SecX"]
        self.assertTrue(unread_admin, "a cashier must not be able to mark owner-only alerts as read")
        # supplier money alerts are owner-only after the role fold
        db = SessionLocal()
        db.add(Notification(title_en="PayX", title_ar="x", message_en="m", message_ar="m", category="payables_overdue", severity="warning"))
        db.commit()
        db.close()
        self.assertIn("PayX", [n["title_en"] for n in self.c.get("/api/notifications", headers=self.h["admin"]).json()])
        self.assertNotIn("PayX", [n["title_en"] for n in self.c.get("/api/notifications", headers=self.h["pharmacist"]).json()])
        self.assertEqual(self.c.post("/api/notifications/scan", headers=self.h["admin"]).json()["status"], "ok")
        cats = {n["category"] for n in self.c.get("/api/notifications?category=low_stock", headers=self.h["admin"]).json()}
        self.assertLessEqual(cats, {"low_stock"})

    def test_user_can_mute_a_category_for_self_only(self):
        self.scan()
        admin_before = [n for n in self.c.get("/api/notifications", headers=self.h["admin"]).json() if n["category"] == "low_stock"]
        self.assertTrue(admin_before)
        r = self.c.put("/api/notifications/preferences", json={"muted": ["low_stock"]}, headers=self.h["admin"])
        self.assertEqual(r.json()["muted"], ["low_stock"])
        after = self.c.get("/api/notifications", headers=self.h["admin"]).json()
        self.assertFalse([n for n in after if n["category"] == "low_stock"])
        # unread count used by the badge follows the same filter
        unread = self.c.get("/api/notifications?unread_only=true", headers=self.h["admin"]).json()
        self.assertFalse([n for n in unread if n["category"] == "low_stock"])
        # another user is unaffected
        self.assertEqual(self.c.get("/api/notifications/preferences", headers=self.h["cashier"]).json()["muted"], [])
        # security cannot be muted, junk is refused
        self.assertEqual(self.c.put("/api/notifications/preferences", json={"muted": ["security"]}, headers=self.h["admin"]).status_code, 422)
        self.assertEqual(self.c.put("/api/notifications/preferences", json={"muted": "low_stock"}, headers=self.h["admin"]).status_code, 422)
        self.c.put("/api/notifications/preferences", json={"muted": []}, headers=self.h["admin"])
        again = self.c.get("/api/notifications", headers=self.h["admin"]).json()
        self.assertTrue([n for n in again if n["category"] == "low_stock"])


if __name__ == "__main__":
    unittest.main()
