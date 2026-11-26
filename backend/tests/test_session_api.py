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

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, AuditLog, SystemSetting, WorkSession  # noqa: E402
from app.seed import seed_database  # noqa: E402
from app import sessions as S  # noqa: E402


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
        self.assertEqual({x["role"] for x in lst["sessions"]}, {"cashier"})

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
        s.last_activity_at = datetime.now() - timedelta(minutes=30)
        s.started_at = datetime.now() - timedelta(minutes=45)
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

    def test_manager_closes_forgotten_session_with_audit_and_others_cannot(self):
        j, hc = self.login("cashier", "cash123")
        _, ha = self.login("admin", "admin123")
        sid = j["session"]["id"]
        db = SessionLocal(); db.get(WorkSession, sid).started_at = datetime.now() - timedelta(hours=3); db.commit(); db.close()
        end = (datetime.now() - timedelta(minutes=1)).isoformat()
        self.assertEqual(self.c.post(f"/api/sessions/{sid}/close", json={"ended_at": end}, headers=hc).status_code, 403)
        r = self.c.post(f"/api/sessions/{sid}/close", json={"ended_at": (datetime.now() - timedelta(days=1)).isoformat()}, headers=ha)
        self.assertEqual(r.status_code, 400)
        r = self.c.post(f"/api/sessions/{sid}/close", json={"ended_at": end}, headers=ha)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "closed")
        db = SessionLocal()
        self.assertIsNotNone(db.query(AuditLog).filter(AuditLog.action == "SESSION_CORRECTED").first())
        row = db.query(Attendance).filter(Attendance.session_id == sid).first()
        self.assertIsNotNone(row.check_out)
        # the manual-correction endpoint refuses session rows
        self.assertEqual(self.c.put(f"/api/attendance/{row.id}", json={"check_out": end}, headers=ha).status_code, 409)
        db.close()


if __name__ == "__main__":
    unittest.main()
