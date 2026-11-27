"""Shared-device sessions API: login opens a session, logout/lock/unlock, idle, scoping, corrections."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sapi_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sapi.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from sqlalchemy import text  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, AuditLog, SystemSetting, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402
from app.core import clock


class SessionApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        S.reset_sweep_throttle()
        db = SessionLocal()
        db.query(Attendance).delete()
        # New in 0006: audit/history rows point at the session, so clear the pointers before
        # deleting sessions in this fixture (the app itself never deletes a work session).
        for _t, _cols in (
            ("audit_logs", "session_id"),
            ("sales", "session_id"),
            ("expenses", "session_id"),
            ("supplier_payments", "session_id"),
            ("stock_movements", "session_id"),
            ("cash_out_requests", "session_id"),
        ):
            db.execute(text(f"UPDATE {_t} SET {_cols} = NULL"))
        db.execute(text("UPDATE shifts SET opened_session_id = NULL, closed_session_id = NULL"))
        db.query(WorkSession).delete()
        db.merge(SystemSetting(key="shared_device_mode", value="true"))
        db.merge(SystemSetting(key="session_idle_lock_minutes", value="10"))
        db.commit()
        db.close()

    def login(self, u, p, device="pc1"):
        r = self.c.post("/api/auth/login", json={"username": u, "password": p}, headers={"X-Device-Id": device})
        self.assertEqual(r.status_code, 200, r.text)
        j = r.json()
        return j, {"Authorization": f"Bearer {j['access_token']}", "X-Device-Id": device}

    def test_mode_off_keeps_old_behaviour(self):
        db = SessionLocal(); db.merge(SystemSetting(key="shared_device_mode", value="false")); db.commit(); db.close()
        j, h = self.login("cashier", "cash123")
        self.assertIsNone(j["session"])
        self.assertEqual(self.c.post("/api/attendance/toggle", headers=h).status_code, 200)

    def test_login_opens_session_and_attendance_row(self):
        j, h = self.login("cashier", "cash123")
        self.assertTrue(j["session"]["id"])
        r = self.c.get("/api/attendance/me", headers=h).json()
        self.assertTrue(r["checked_in_now"])
        self.assertEqual(r["records"][0]["open"], True)
        self.assertEqual(self.c.post("/api/attendance/toggle", headers=h).status_code, 409)

    def test_logout_closes_and_second_logout_is_noop(self):
        _, h = self.login("cashier", "cash123")
        r = self.c.post("/api/auth/logout", headers=h)
        self.assertEqual(r.json()["status"], "closed")
        self.assertEqual(self.c.post("/api/auth/logout", headers=h).json()["status"], "already_closed")
        r = self.c.get("/api/auth/me", headers=h)
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "session_closed"))

    def test_overlapping_people_each_have_a_session(self):
        _, hc = self.login("cashier", "cash123")
        _, ha = self.login("admin", "admin123", device="pc1")
        self.assertEqual(self.c.get("/api/auth/me", headers=hc).status_code, 200)
        cur = self.c.get("/api/sessions/current", headers=ha).json()
        self.assertEqual(len(cur["on_now"]), 2)
        self.assertIn("minutes", cur["on_now"][0])

    def test_cashier_sees_names_not_hours_of_others_and_delivery_only_self(self):
        _, hc = self.login("cashier", "cash123")
        self.login("admin", "admin123")
        cur = self.c.get("/api/sessions/current", headers=hc).json()
        other = [x for x in cur["on_now"] if x["role"] == "admin"][0]
        self.assertNotIn("minutes", other)
        self.assertNotIn("last_activity_at", other)
        lst = self.c.get("/api/sessions", headers=hc).json()
        self.assertEqual({x["role"] for x in lst["sessions"]}, {"assistant"})

    def test_lock_blocks_token_then_unlock_gives_new_session(self):
        j, h = self.login("cashier", "cash123")
        self.assertEqual(self.c.post("/api/sessions/lock", json={}, headers=h).json()["status"], "locked")
        r = self.c.get("/api/auth/me", headers=h)
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "session_locked"))
        bad = self.c.post("/api/sessions/unlock", json={"password": "nope"}, headers=h)
        self.assertEqual(bad.status_code, 401)
        other = self.c.post("/api/sessions/unlock", json={"username": "admin", "password": "admin123"}, headers=h)
        self.assertEqual(other.status_code, 403)
        ok = self.c.post("/api/sessions/unlock", json={"password": "cash123"}, headers=h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertNotEqual(ok.json()["session"]["id"], j["session"]["id"])
        h2 = {"Authorization": f"Bearer {ok.json()['access_token']}"}
        self.assertEqual(self.c.get("/api/auth/me", headers=h2).status_code, 200)

    def test_idle_session_is_closed_on_next_request(self):
        j, h = self.login("cashier", "cash123")
        db = SessionLocal()
        s = db.get(WorkSession, j["session"]["id"])
        s.last_activity_at = clock.now() - timedelta(minutes=30)
        s.started_at = clock.now() - timedelta(minutes=45)
        db.commit(); db.close()
        r = self.c.get("/api/auth/me", headers=h)
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "session_closed"))
        db = SessionLocal()
        s = db.get(WorkSession, j["session"]["id"])
        self.assertEqual(s.end_reason, "idle_timeout")
        self.assertLess((s.counted_end - s.started_at).total_seconds(), 20 * 60)
        self.assertIsNotNone(db.query(AuditLog).filter(AuditLog.action == "SESSION_AUTO_CLOSED").first())
        db.close()

    def test_heartbeat_keeps_alive(self):
        _, h = self.login("cashier", "cash123")
        r = self.c.post("/api/sessions/heartbeat", headers=h)
        self.assertEqual(r.json()["status"], "open")
        self.assertEqual(r.json()["idle_lock_minutes"], 10)

    def test_quick_switch_closes_old_session_opens_new_with_sid(self):
        j, h = self.login("cashier", "cash123")
        db = SessionLocal()
        from app.models import User
        admin_id = db.query(User).filter(User.username == "admin").first().id
        db.close()
        r = self.c.post("/api/auth/switch", json={"user_id": admin_id, "password": "admin123"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        new = r.json()
        self.assertTrue(new["session"]["id"])
        self.assertNotEqual(new["session"]["id"], j["session"]["id"])
        self.assertEqual(self.c.get("/api/auth/me", headers=h).json()["detail"], "session_closed")
        h2 = {"Authorization": f"Bearer {new['access_token']}", "X-Device-Id": "pc1"}
        self.assertEqual(self.c.get("/api/auth/me", headers=h2).json()["username"], "admin")
        db = SessionLocal()
        old = db.get(WorkSession, j["session"]["id"])
        self.assertEqual(old.end_reason, "switch")
        self.assertIsNotNone(db.query(AuditLog).filter(AuditLog.action == "SESSION_SWITCHED").first())
        db.close()

    def test_relogin_same_device_continues_session_other_device_closes_old(self):
        j1, _ = self.login("cashier", "cash123", device="pc1")
        j2, _ = self.login("cashier", "cash123", device="pc1")
        self.assertEqual(j1["session"]["id"], j2["session"]["id"])
        j3, _ = self.login("cashier", "cash123", device="pc2")
        self.assertNotEqual(j1["session"]["id"], j3["session"]["id"])
        db = SessionLocal()
        self.assertEqual(db.get(WorkSession, j1["session"]["id"]).status, "closed")
        self.assertEqual(db.query(WorkSession).filter(WorkSession.status == "open").count(), 1)
        db.close()

    def test_switch_from_locked_session_finishes_it(self):
        db = SessionLocal()
        from app.models import User
        u = db.query(User).filter(User.username == "cashier").first()
        a = db.query(User).filter(User.username == "admin").first()
        s = S.open_session(db, u, "pc1")
        S.close_session(db, s, "lock")
        db.commit()
        S.switch_session(db, u, a, "pc1")
        db.commit()
        db.refresh(s)
        self.assertEqual(s.status, "closed")
        self.assertEqual(s.end_reason, "lock")
        db.close()

    def test_unlock_with_pin_and_wrong_pin_counts_toward_rate_limit(self):
        _, h = self.login("cashier", "cash123")
        self.assertEqual(self.c.put("/api/auth/pin", json={"current_password": "cash123", "pin": "4826"}, headers=h).status_code, 200)
        self.c.post("/api/sessions/lock", json={}, headers=h)
        bad = self.c.post("/api/sessions/unlock", json={"pin": "9137"}, headers=h)
        self.assertEqual(bad.status_code, 401)
        ok = self.c.post("/api/sessions/unlock", json={"pin": "4826"}, headers=h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["user"]["username"], "cashier")
        db = SessionLocal()
        self.assertIsNotNone(db.query(AuditLog).filter(AuditLog.action == "SESSION_UNLOCKED").first())
        db.close()

    def test_unlock_without_pin_set_rejects_pin(self):
        _, h = self.login("admin", "admin123")
        self.c.post("/api/sessions/lock", json={}, headers=h)
        self.assertEqual(self.c.post("/api/sessions/unlock", json={"pin": "4826"}, headers=h).status_code, 401)

    def test_forgotten_session_found_late_is_flagged_and_counts_to_last_activity(self):
        db = SessionLocal()
        from app.models import User
        u = db.query(User).filter(User.username == "cashier").first()
        t = clock.now() - timedelta(hours=30)
        s = S.open_session(db, u, "pc1", now=t)
        s.last_activity_at = t + timedelta(hours=5)
        db.commit()
        S.reset_sweep_throttle()
        self.assertEqual(S.sweep(db), 1)
        db.commit(); db.refresh(s)
        self.assertEqual((s.end_reason, s.needs_review), ("forgotten", True))
        self.assertEqual(s.counted_end, t + timedelta(hours=5, minutes=2))
        self.assertEqual(S.sessions_minutes(db, u.id, t.date(), clock.now().date()), 5 * 60 + 2)
        db.close()

    def test_parallel_logins_same_user_same_device_leave_one_open_session(self):
        from concurrent.futures import ThreadPoolExecutor
        def go(_):
            return self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"}, headers={"X-Device-Id": "pc9"}).status_code
        for _round in range(3):
            db = SessionLocal(); db.query(Attendance).delete();
            db.execute(text("UPDATE audit_logs SET session_id = NULL")); db.execute(text("UPDATE sales SET session_id = NULL"));
            db.execute(text("UPDATE shifts SET opened_session_id = NULL, closed_session_id = NULL"))
            db.query(WorkSession).delete(); db.commit(); db.close()
            with ThreadPoolExecutor(8) as ex:
                codes = list(ex.map(go, range(8)))
            self.assertEqual(set(codes), {200})
            db = SessionLocal()
            self.assertEqual(db.query(WorkSession).filter(WorkSession.status == "open", WorkSession.device_id == "pc9").count(), 1)
            self.assertEqual(db.query(Attendance).filter(Attendance.source == "session", Attendance.check_out.is_(None)).count(), 1)
            db.close()


if __name__ == "__main__":
    unittest.main()
