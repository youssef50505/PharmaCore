"""Shared single-device mode: security review of PIN and session logic (lane F).

Contract: docs/shared-device-sessions-contract.md (lane A) and lane B's
quick-switch contract (PUT/DELETE /api/auth/pin, GET /api/auth/switch-roster,
POST /api/auth/switch with PIN check + rate limit).

Covers: PIN storage (hashed, never leaked), PIN lifecycle permissions,
switch session semantics (one transaction, old token dies), switch rate
limiting, session fixation, and branch scoping of session admin actions.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ssec_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ssec.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

USERS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
    "delivery": ("delivery", "deliver123"),
}

# Switch reuses the standard login throttle (security.py) with keys
# pin:<target_user_id> and pinip:<ip>: 5 failures free, the 5th arms a 15s wait
# (doubling to 300s max), so the 6th consecutive attempt answers 429 with
# Retry-After. Wrong PIN/password = 403, unauthenticated = 401, bad body 400/422.
SWITCH_FREE_FAILURES = 5


def set_setting(key, value):
    db = SessionLocal()
    try:
        row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
        if row:
            row.value = str(value)
        else:
            db.add(SystemSetting(key=key, value=str(value)))
        db.commit()
    finally:
        db.close()


def user_by_name(username):
    db = SessionLocal()
    try:
        return db.query(User).filter(User.username == username).first()
    finally:
        db.close()


def assert_no_pin_leak(testcase, payload, path="root"):
    """Recursively assert no PIN material appears anywhere in a JSON response."""
    if isinstance(payload, dict):
        for k, v in payload.items():
            lk = str(k).lower()
            testcase.assertNotIn("pin_hash", lk, f"pin_hash leaked at {path}.{k}")
            testcase.assertNotEqual(lk, "pin", f"pin value leaked at {path}.{k}")
            testcase.assertNotIn("pin_set_at", lk, f"pin_set_at leaked at {path}.{k}")
            assert_no_pin_leak(testcase, v, f"{path}.{k}")
    elif isinstance(payload, list):
        for i, v in enumerate(payload):
            assert_no_pin_leak(testcase, v, f"{path}[{i}]")


class SharedDeviceSecurityTests(unittest.TestCase):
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
        set_setting("shared_device_mode", "true")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def login(self, username):
        u, p = USERS[username]
        r = self.c.post("/api/auth/login", json={"username": u, "password": p})
        self.assertEqual(r.status_code, 200, f"{username}: {r.text}")
        body = r.json()
        return body, {"Authorization": f"Bearer {body['access_token']}"}

    # -- PIN lifecycle ---------------------------------------------------
    def test_01_set_pin_stores_only_a_hash(self):
        _, h = self.login("cashier")
        r = self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": "1357"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        assert_no_pin_leak(self, r.json())
        u = user_by_name("cashier")
        self.assertTrue(u.pin_hash, "pin_hash must be stored")
        self.assertNotEqual(u.pin_hash, "1357", "PIN must never be stored in plain text")
        # Assert on the PIN handling, not the hash text: a random salt can legitimately contain "1357".
        self.assertTrue(sec.pin_matches("1357", u.pin_hash), "stored hash must verify the PIN that was set")
        self.assertFalse(sec.pin_matches("1358", u.pin_hash), "stored hash must reject a wrong PIN")
        self.assertGreaterEqual(len(u.pin_hash), 32, "PIN hash should be a real KDF output")
        self.assertIsNotNone(u.pin_set_at)

    def test_02_pin_never_leaks_in_any_response(self):
        _, h = self.login("cashier")
        self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": "1357"}, headers=h)
        _, hadmin = self.login("admin")
        for path, headers in [
            ("/api/auth/me", h),
            ("/api/auth/switch-roster", h),
            ("/api/users", hadmin),
            ("/api/sessions/current", hadmin),
        ]:
            r = self.c.get(path, headers=headers)
            self.assertEqual(r.status_code, 200, f"{path}: {r.text}")
            assert_no_pin_leak(self, r.json(), path)

    def test_03_pin_delete_is_privileged(self):
        _, h = self.login("cashier")
        self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": "1357"}, headers=h)
        cashier = user_by_name("cashier")
        _, hdel = self.login("delivery")
        r = self.c.delete(f"/api/auth/pin/{cashier.id}", headers=hdel)
        self.assertEqual(r.status_code, 403, r.text)
        _, hadmin = self.login("admin")
        r = self.c.delete(f"/api/auth/pin/{cashier.id}", headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(user_by_name("cashier").pin_hash or "")

    # -- switch semantics --------------------------------------------------
    def test_04_switch_closes_old_opens_new_and_kills_old_token(self):
        _, hpharm = self.login("pharmacist")
        _, hcash = self.login("cashier")
        self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": "1357"}, headers=hcash)
        old_sid = sec.decode_token(hpharm["Authorization"][7:]).get("sid")
        from app.models import WorkSession

        db = SessionLocal()
        try:
            cashier_sessions_before = db.query(WorkSession).filter(WorkSession.user_id == user_by_name("cashier").id).count()
        finally:
            db.close()
        r = self.c.post(
            "/api/auth/switch",
            json={"user_id": user_by_name("cashier").id, "pin": "1357"},
            headers=hpharm,
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("access_token", body)
        self.assertEqual((body.get("switched_from") or {}).get("username"), USERS["pharmacist"][0])
        self.assertIn("session", body)
        assert_no_pin_leak(self, body)
        # new token works and belongs to the cashier
        hnew = {"Authorization": f"Bearer {body['access_token']}"}
        r = self.c.get("/api/auth/me", headers=hnew)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["username"], USERS["cashier"][0])
        # the pharmacist's token is dead (its session was closed by the switch)
        r = self.c.get("/api/auth/me", headers=hpharm)
        self.assertEqual(r.status_code, 401, r.text)
        # old session closed with reason switch, new one opened, one transaction
        db = SessionLocal()
        try:
            old = db.query(WorkSession).filter(WorkSession.id == old_sid).first()
            self.assertEqual(old.status, "closed")
            self.assertEqual(old.end_reason, "switch")
            new = db.query(WorkSession).filter(WorkSession.id == body["session"]["id"]).first()
            self.assertEqual(new.status, "open")
            self.assertEqual(new.start_reason, "switch")
            cashier_sessions_after = db.query(WorkSession).filter(WorkSession.user_id == user_by_name("cashier").id).count()
            self.assertEqual(
                cashier_sessions_after, cashier_sessions_before + 1,
                "one switch must open exactly ONE new session for the target (no spurious double-open)",
            )
            actions = [a.action for a in db.query(AuditLog).order_by(AuditLog.id).all()]
            self.assertTrue(
                {"USER_SWITCH", "SESSION_SWITCHED"} & set(actions),
                "switch must be audited (USER_SWITCH per lane B, SESSION_SWITCHED per lane A contract)",
            )
        finally:
            db.close()

    def test_05_switch_wrong_pin_rejected_and_rate_limited(self):
        _, hpharm = self.login("pharmacist")
        _, hcash = self.login("cashier")
        self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": "1357"}, headers=hcash)
        statuses = []
        # 9361 is a valid-format but wrong PIN (weak-format rejections are a
        # separate test; here we exercise the verify + throttle path)
        for _ in range(SWITCH_FREE_FAILURES + 2):
            r = self.c.post(
                "/api/auth/switch",
                json={"user_id": user_by_name("cashier").id, "pin": "9361"},
                headers=hpharm,
            )
            statuses.append(r.status_code)
            if r.status_code == 429:
                break
        self.assertEqual(
            statuses[: SWITCH_FREE_FAILURES], [403] * SWITCH_FREE_FAILURES,
            f"wrong PIN must be 403 for the free failures: {statuses}",
        )
        self.assertEqual(statuses[-1], 429,
                         f"after {SWITCH_FREE_FAILURES} failures the next attempt must be 429: {statuses}")
        if statuses[-1] == 429:
            r = self.c.post(
                "/api/auth/switch",
                json={"user_id": user_by_name("cashier").id, "pin": "9361"},
                headers=hpharm,
            )
            self.assertIn("retry-after", {k.lower() for k in r.headers.keys()},
                          "429 must carry Retry-After")
        # and the wrong tries must not have touched the pharmacist's session
        r = self.c.get("/api/auth/me", headers=hpharm)
        self.assertEqual(r.status_code, 200, r.text)

    def test_05b_weak_and_malformed_pins_rejected(self):
        _, h = self.login("cashier")
        for bad in ("1111", "0000", "1234", "4321", "123", "123456789", "abcd"):
            r = self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": bad}, headers=h)
            self.assertIn(r.status_code, (400, 422), f"weak/malformed PIN {bad!r} accepted: {r.status_code}")
        # a normal 4-8 digit PIN still works after the rejections
        r = self.c.put("/api/auth/pin", json={"current_password": USERS["cashier"][1], "pin": "5826"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_06_switch_requires_a_credential(self):
        _, hpharm = self.login("pharmacist")
        r = self.c.post(
            "/api/auth/switch",
            json={"user_id": user_by_name("cashier").id},
            headers=hpharm,
        )
        self.assertIn(r.status_code, (400, 401, 403, 422, 429), r.text)

    # -- session fixation / token hygiene ----------------------------------
    def test_07_sid_lifecycle_continuation_then_fresh_after_logout(self):
        b1, h1 = self.login("cashier")
        sid1 = sec.decode_token(b1["access_token"]).get("sid")
        self.assertTrue(sid1)
        # lane A: same person + same device continues the same session (same sid)
        b1b, _ = self.login("cashier")
        self.assertEqual(sid1, sec.decode_token(b1b["access_token"]).get("sid"))
        # after logout the old token dies and the next login mints a fresh sid
        r = self.c.post("/api/auth/logout", headers=h1)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get("/api/auth/me", headers=h1)
        self.assertEqual(r.status_code, 401, r.text)
        b2, _ = self.login("cashier")
        sid2 = sec.decode_token(b2["access_token"]).get("sid")
        self.assertTrue(sid2)
        self.assertNotEqual(sid1, sid2, "session fixation: a fresh login must mint a new sid")

    def test_08_forged_sid_is_rejected(self):
        b, h = self.login("cashier")
        payload = sec.decode_token(b["access_token"])
        if not payload.get("sid"):
            self.skipTest("no sid claim in this build")
        payload["sid"] = int(payload["sid"]) + 999999
        import jwt as pyjwt

        forged = pyjwt.encode(payload, sec.SECRET_KEY, algorithm=sec.ALGORITHM)
        r = self.c.get("/api/auth/me", headers={"Authorization": f"Bearer {forged}"})
        self.assertIn(r.status_code, (401, 403), r.text)

    # -- branch scoping of session admin ------------------------------------
    def test_09_shift_manager_cannot_close_sessions_in_another_branch(self):
        _, h = self.login("cashier")
        sid = sec.decode_token(h["Authorization"][7:]).get("sid")
        db = SessionLocal()
        try:
            other = Branch(name_en="Other Branch", name_ar="فرع آخر", code="BR2")
            db.add(other)
            db.commit()
            db.refresh(other)
            mgr = User(
                username="mgr2",
                full_name_en="Other Manager",
                full_name_ar="مدير آخر",
                password_hash=sec.hash_password("mgr2123"),
                role="shift_manager",
                branch_id=other.id,
            )
            db.add(mgr)
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/auth/login", json={"username": "mgr2", "password": "mgr2123"})
        self.assertEqual(r.status_code, 200, r.text)
        h2 = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = self.c.post(
            f"/api/sessions/{sid}/close",
            json={"ended_at": clock.now().isoformat()},
            headers=h2,
        )
        self.assertIn(r.status_code, (403, 404), r.text)

    def test_10_sessions_endpoints_require_auth(self):
        for path in ["/api/sessions", "/api/sessions/current"]:
            r = self.c.get(path)
            self.assertEqual(r.status_code, 401, f"{path} must require auth")
        r = self.c.post("/api/sessions/heartbeat")
        self.assertEqual(r.status_code, 401, r.text)
        r = self.c.post("/api/sessions/lock", json={})
        self.assertEqual(r.status_code, 401, r.text)


if __name__ == "__main__":
    unittest.main()
