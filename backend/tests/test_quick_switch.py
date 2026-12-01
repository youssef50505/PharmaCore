"""Quick user switch on a shared device: PIN storage (hashed), switch, roster, rate limit, audit."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_qs_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'qs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.security as sec  # noqa: E402
from app.modules.auth import session_hooks  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PW = {"admin": "admin123", "cashier": "cash123", "pharmacist": "pharma123", "delivery": "deliver123", "inventory": "inv123"}


class QuickSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        from app.models import LoginThrottle
        db = SessionLocal()
        db.query(LoginThrottle).delete()
        db.commit()
        db.close()

    def login(self, u):
        r = self.client.post("/api/auth/login", json={"username": u, "password": PW[u]})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()["user"]

    def set_pin(self, u, pin):
        h, user = self.login(u)
        r = self.client.put("/api/auth/pin", json={"current_password": PW[u], "pin": pin}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        return user

    def test_pin_is_hashed_and_validated(self):
        h, user = self.login("cashier")
        bad = self.client.put("/api/auth/pin", json={"current_password": "nope", "pin": "4821"}, headers=h)
        self.assertEqual(bad.status_code, 400)
        for weak in ["12", "abcd", "1234", "0000", "1111", "123456789"]:
            r = self.client.put("/api/auth/pin", json={"current_password": PW["cashier"], "pin": weak}, headers=h)
            self.assertEqual(r.status_code, 400, weak)
        self.set_pin("cashier", "4821")
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            scheme, salt, hex_digest = u.pin_hash.split("$", 2)
            self.assertTrue(scheme.startswith("pbkdf2_sha256"))
            self.assertEqual(len(hex_digest), 64)  # a sha256 hex digest, not the 4-digit PIN
            # the plain PIN is never stored: it is neither the value nor its prefix
            # (a bare assertNotIn flakes ~1/2000 when the random hash contains the substring)
            self.assertNotEqual(u.pin_hash, "4821")
            self.assertFalse(u.pin_hash.startswith("4821"))
        finally:
            db.close()

    def test_switch_with_pin_returns_login_shape_and_audits(self):
        self.set_pin("cashier", "4821")
        h, admin = self.login("admin")
        cashier_id = self.login("cashier")[1]["id"]
        calls = []
        spy = lambda db, a, b, req: calls.append((a.username, b.username))  # noqa: E731
        session_hooks.register_switch(spy)
        r = self.client.post("/api/auth/switch", json={"user_id": cashier_id, "pin": "4821"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["user"]["username"], "cashier")
        self.assertEqual(body["switched_from"]["username"], "admin")
        self.assertIn("permissions", body["user"])
        me = self.client.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
        self.assertEqual(me.json()["username"], "cashier")
        session_hooks._switch.remove(spy)
        self.assertEqual(calls, [("admin", "cashier")])
        db = SessionLocal()
        try:
            self.assertGreaterEqual(db.query(AuditLog).filter(AuditLog.action == "USER_SWITCH").count(), 1)
        finally:
            db.close()

    def test_wrong_pin_rejected_throttled_and_audited(self):
        self.set_pin("pharmacist", "7391")
        h, _ = self.login("admin")
        pid = next(x["id"] for x in self.client.get("/api/auth/switch-roster", headers=h).json() if x["role"] == "pharmacist")
        for _ in range(sec.LOGIN_FREE_TRIES):
            r = self.client.post("/api/auth/switch", json={"user_id": pid, "pin": "0852"}, headers=h)
            self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/auth/switch", json={"user_id": pid, "pin": "7391"}, headers=h)
        self.assertEqual(r.status_code, 429)  # even the right PIN waits
        db = SessionLocal()
        try:
            self.assertGreaterEqual(db.query(AuditLog).filter(AuditLog.action == "SWITCH_FAILED").count(), 5)
        finally:
            db.close()

    def test_owner_is_notified_once_when_the_throttle_starts(self):
        from app.models import Notification
        self.set_pin("pharmacist", "7391")
        h, _ = self.login("admin")
        pid = next(x["id"] for x in self.client.get("/api/auth/switch-roster", headers=h).json() if x["role"] == "pharmacist")
        db = SessionLocal()
        try:
            before = db.query(Notification).filter(Notification.title_en.like("Repeated wrong PIN%")).count()
        finally:
            db.close()
        for _ in range(sec.LOGIN_FREE_TRIES):
            self.client.post("/api/auth/switch", json={"user_id": pid, "pin": "0852"}, headers=h)
        self.client.post("/api/auth/switch", json={"user_id": pid, "pin": "0852"}, headers=h)  # 429, no new alert
        db = SessionLocal()
        try:
            after = db.query(Notification).filter(Notification.title_en.like("Repeated wrong PIN%")).all()
            self.assertEqual(len(after), before + 1)
            self.assertEqual(after[-1].category, "security")
        finally:
            db.close()

    def test_switch_needs_auth_and_credential(self):
        r = self.client.post("/api/auth/switch", json={"user_id": 1, "pin": "4821"})
        self.assertEqual(r.status_code, 401)
        h, _ = self.login("admin")
        uid = next(x["id"] for x in self.client.get("/api/auth/switch-roster", headers=h).json() if x["role"] == "delivery")
        # delivery has no PIN yet: PIN switch refused, password works
        r = self.client.post("/api/auth/switch", json={"user_id": uid, "pin": "4821"}, headers=h)
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/auth/switch", json={"user_id": uid, "password": PW["delivery"]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["user"]["role"], "delivery")
        hd = {"Authorization": f"Bearer {r.json()['access_token']}"}
        admin_id = next(x["id"] for x in self.client.get("/api/auth/switch-roster", headers=hd).json() if x["role"] == "admin")
        r = self.client.post("/api/auth/switch", json={"user_id": admin_id}, headers=hd)
        self.assertEqual(r.status_code, 400)

    def test_cannot_switch_to_self_or_inactive(self):
        h, me = self.login("admin")
        r = self.client.post("/api/auth/switch", json={"user_id": me["id"], "password": PW["admin"]}, headers=h)
        self.assertEqual(r.status_code, 400)
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "inventory").first()
            uid = u.id
            u.is_active = False
            db.commit()
        finally:
            db.close()
        r = self.client.post("/api/auth/switch", json={"user_id": uid, "password": "inv123"}, headers=h)
        self.assertEqual(r.status_code, 403)
        self.assertNotIn(uid, [x["id"] for x in self.client.get("/api/auth/switch-roster", headers=h).json()])

    def test_roster_has_no_secrets_and_is_branch_scoped(self):
        self.set_pin("cashier", "4821")
        h, me = self.login("cashier")
        rows = self.client.get("/api/auth/switch-roster", headers=h).json()
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(set(row), {"id", "full_name_en", "full_name_ar", "role", "has_pin", "needs_credential", "pin_only"})
        self.assertTrue(next(x for x in rows if x["id"] == me["id"])["has_pin"])
        self.assertEqual(self.client.get("/api/auth/switch-roster").status_code, 401)

    def set_setting(self, value):
        from app.models import SystemSetting
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "session_pin_required").first()
            if row:
                row.value = value
            else:
                db.add(SystemSetting(key="session_pin_required", value=value))
            db.commit()
        finally:
            db.close()

    def test_pin_required_setting(self):
        h, _ = self.login("admin")
        rows = {x["role"]: x for x in self.client.get("/api/auth/switch-roster", headers=h).json()}
        did = rows["delivery"]["id"]
        self.set_setting("false")
        # setting off: a tap switches a plain employee without a PIN, but never owner/shift manager
        r = self.client.post("/api/auth/switch", json={"user_id": did}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        hd = {"Authorization": f"Bearer {r.json()['access_token']}"}
        self.assertEqual(self.client.post("/api/auth/switch", json={"user_id": rows["admin"]["id"]}, headers=hd).status_code, 400)
        self.assertEqual(self.client.post("/api/auth/switch", json={"user_id": rows["pharmacist"]["id"]}, headers=hd).status_code, 400)  # pharmacist holds the drawer now
        # setting on: a tap is refused, and once a PIN exists the password no longer works for switching
        self.set_setting("true")
        h, _ = self.login("admin")
        self.assertEqual(self.client.post("/api/auth/switch", json={"user_id": did}, headers=h).status_code, 400)
        self.set_pin("delivery", "6420")
        h, _ = self.login("admin")
        r = self.client.post("/api/auth/switch", json={"user_id": did, "password": PW["delivery"]}, headers=h)
        self.assertEqual(r.status_code, 403)
        r = self.client.post("/api/auth/switch", json={"user_id": did, "pin": "6420"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.set_setting("false")

    def test_switch_moves_the_work_session_in_shared_mode(self):
        from app.models import WorkSession
        self.set_setting("false")
        db = SessionLocal()
        try:
            from app.models import SystemSetting
            row = db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").first()
            if row:
                row.value = "true"
            else:
                db.add(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        try:
            h, admin = self.login("admin")
            pu = self.set_pin("pharmacist", "5937")
            pid = pu["id"]
            r = self.client.post("/api/auth/switch", json={"user_id": pid, "pin": "5937"}, headers=h)
            self.assertEqual(r.status_code, 200, r.text)
            db = SessionLocal()
            try:
                mine = db.query(WorkSession).filter(WorkSession.user_id == pid, WorkSession.status == "open").all()
                self.assertEqual(len(mine), 1)
                self.assertEqual(mine[0].start_reason, "switch")
                self.assertEqual(db.query(WorkSession).filter(WorkSession.user_id == pid, WorkSession.start_reason == "switch").count(), 1)  # not opened twice
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").update({"value": "false"})
                db.commit()
            finally:
                db.close()

    def test_users_list_shows_has_pin_never_the_hash(self):
        self.set_pin("cashier", "4821")
        h, _ = self.login("admin")
        rows = self.client.get("/api/users", headers=h).json()
        self.assertTrue(next(u for u in rows if u["username"] == "cashier")["has_pin"])
        self.assertNotIn("pin_hash", rows[0])
        self.assertNotIn("pbkdf2", str(rows))

    def test_owner_password_reset_also_clears_the_pin(self):
        self.set_pin("delivery", "8264")
        h, _ = self.login("admin")
        uid = next(u["id"] for u in self.client.get("/api/users", headers=h).json() if u["username"] == "delivery")
        r = self.client.put(f"/api/users/{uid}", json={"password": "NewPass#12345"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(next(u for u in self.client.get("/api/users", headers=h).json() if u["id"] == uid)["has_pin"])
        PW["delivery"] = "NewPass#12345"

    def test_switch_works_from_a_locked_screen_and_keeps_the_device(self):
        from app.models import SystemSetting, WorkSession
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").first()
            if row:
                row.value = "true"
            else:
                db.add(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        try:
            dev = {"X-Device-Id": "pc1"}
            r = self.client.post("/api/auth/login", json={"username": "admin", "password": PW["admin"]}, headers=dev)
            self.assertEqual(r.status_code, 200, r.text)
            h = {"Authorization": f"Bearer {r.json()['access_token']}", **dev}
            self.assertEqual(self.client.post("/api/sessions/lock", json={}, headers=h).status_code, 200)
            self.assertEqual(self.client.get("/api/auth/me", headers=h).status_code, 401)  # locked: normal API refused
            roster = self.client.get("/api/auth/switch-roster", headers=h)
            self.assertEqual(roster.status_code, 200, roster.text)
            pu = self.set_pin("pharmacist", "5937")
            pid = pu["id"]
            r = self.client.post("/api/auth/switch", json={"user_id": pid, "pin": "5937"}, headers=h)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIsNotNone(r.json()["session"])
            self.assertEqual(r.json()["session"]["device_id"], "pc1")
            db = SessionLocal()
            try:
                admin_open = db.query(WorkSession).filter(WorkSession.user_id == 1, WorkSession.status.in_(["open", "locked"])).count()
                self.assertEqual(admin_open, 0)  # the locked session was finished by the switch
            finally:
                db.close()
            nh = {"Authorization": f"Bearer {r.json()['access_token']}", **dev}
            self.assertEqual(self.client.get("/api/auth/me", headers=nh).json()["username"], "pharmacist")
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").update({"value": "false"})
                db.commit()
            finally:
                db.close()

    def test_parallel_switches_leave_one_open_session(self):
        import threading
        from app.models import SystemSetting, WorkSession
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").first()
            if row:
                row.value = "true"
            else:
                db.add(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
        finally:
            db.close()
        try:
            self.set_pin("cashier", "4821")
            dev = {"X-Device-Id": "pc-race"}
            r = self.client.post("/api/auth/login", json={"username": "admin", "password": PW["admin"]}, headers=dev)
            h = {"Authorization": f"Bearer {r.json()['access_token']}", **dev}
            cid = self.login("cashier")[1]["id"]
            codes = []

            def go():
                c = TestClient(app)
                codes.append(c.post("/api/auth/switch", json={"user_id": cid, "pin": "4821"}, headers=h).status_code)

            threads = [threading.Thread(target=go) for _ in range(6)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertTrue(all(c in (200, 401, 409, 429) for c in codes), codes)
            self.assertIn(200, codes)
            db = SessionLocal()
            try:
                open_now = db.query(WorkSession).filter(WorkSession.user_id == cid, WorkSession.device_id == "pc-race", WorkSession.status == "open").count()
                self.assertEqual(open_now, 1)
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "shared_device_mode").update({"value": "false"})
                db.commit()
            finally:
                db.close()

    def test_owner_can_reset_pin_others_cannot(self):
        self.set_pin("cashier", "4821")
        h, _ = self.login("admin")
        cid = self.login("cashier")[1]["id"]
        hc, _ = self.login("cashier")
        self.assertEqual(self.client.delete(f"/api/auth/pin/{cid}", headers=hc).status_code, 403)
        self.assertEqual(self.client.delete(f"/api/auth/pin/{cid}", headers=h).status_code, 200)
        r = self.client.post("/api/auth/switch", json={"user_id": cid, "pin": "4821"}, headers=h)
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
