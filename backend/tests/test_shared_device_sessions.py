"""Shared single-device mode: session-based attendance flows (lane F).

Contract: docs/shared-device-sessions-contract.md (lane A, v1).
Covers: mode gating, login/logout sessions, lock/unlock, idle timeout,
forgotten logout, midnight crossing, two users overlapping, attendance
mirroring, payroll export compatibility, and sessions API scoping.

Every test that needs the not-yet-merged implementation imports it lazily,
so the failure message names the missing piece instead of a collection error.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sds_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sds.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.core.security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, AuditLog, Branch, SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

USERS = {
    "admin": ("admin", "admin123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
    "shift": ("shift", "shift123"),
    "assistant": ("assistant", "assist123"),
    "delivery": ("delivery", "deliver123"),
}


def _sessions_mod():
    import app.modules.auth.sessions as s  # noqa: E402

    return s


def _work_session_cls():
    from app.models import WorkSession  # noqa: E402

    return WorkSession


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


def user_id(username):
    db = SessionLocal()
    try:
        return db.query(User).filter(User.username == username).first().id
    finally:
        db.close()


def session_rows(username=None):
    WorkSession = _work_session_cls()
    db = SessionLocal()
    try:
        q = db.query(WorkSession)
        if username:
            q = q.filter(WorkSession.user_id == user_id(username))
        return q.order_by(WorkSession.id).all()
    finally:
        db.close()


def audit_actions(action_prefix=None):
    db = SessionLocal()
    try:
        q = db.query(AuditLog)
        if action_prefix:
            q = q.filter(AuditLog.action.like(f"{action_prefix}%"))
        return [a.action for a in q.order_by(AuditLog.id).all()]
    finally:
        db.close()


class SharedDeviceFlowTests(unittest.TestCase):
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
        set_setting("shared_device_mode", "true")
        set_setting("session_idle_lock_minutes", "10")
        set_setting("session_idle_grace_minutes", "2")
        set_setting("session_max_hours", "14")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers ---------------------------------------------------------
    def login(self, username, device=None):
        u, p = USERS[username]
        headers = {"X-Device-Id": device} if device else None
        r = self.c.post("/api/auth/login", json={"username": u, "password": p}, headers=headers)
        self.assertEqual(r.status_code, 200, f"{username}: {r.text}")
        body = r.json()
        return body, {"Authorization": f"Bearer {body['access_token']}"}

    def backdate_session(self, username, started_at=None, last_activity_at=None):
        WorkSession = _work_session_cls()
        db = SessionLocal()
        try:
            s = (
                db.query(WorkSession)
                .filter(WorkSession.user_id == user_id(username), WorkSession.ended_at.is_(None))
                .order_by(WorkSession.id.desc())
                .first()
            )
            self.assertIsNotNone(s, f"no open session for {username}")
            if started_at is not None:
                s.started_at = started_at
            if last_activity_at is not None:
                s.last_activity_at = last_activity_at
            db.commit()
            return s.id
        finally:
            db.close()

    def attendance_rows(self, username):
        db = SessionLocal()
        try:
            return (
                db.query(Attendance)
                .filter(Attendance.user_id == user_id(username))
                .order_by(Attendance.work_date, Attendance.id)
                .all()
            )
        finally:
            db.close()

    # -- login / logout --------------------------------------------------
    def test_01_login_opens_session_and_returns_it(self):
        body, _ = self.login("cashier")
        self.assertIn("session", body, "login response must carry the session block")
        sess = body["session"]
        self.assertIn("id", sess)
        self.assertIn("started_at", sess)
        self.assertEqual(sess.get("device_id", "default"), "default")
        payload = sec.decode_token(body["access_token"])
        self.assertEqual(int(payload.get("sid", 0)), sess["id"], "JWT must carry the sid claim")
        rows = session_rows("cashier")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "open")
        self.assertEqual(rows[0].start_reason, "login")
        self.assertIsNone(rows[0].ended_at)
        self.assertIn("SESSION_OPENED", audit_actions("SESSION"))

    def test_02_relogin_same_device_continues_the_same_session(self):
        # lane A (login_session): same person + same device = one continuous block of hours
        b1, _ = self.login("pharmacist")
        b2, _ = self.login("pharmacist")
        self.assertEqual(b1["session"]["id"], b2["session"]["id"],
                         "re-login on the same device must continue the open session")
        rows = session_rows("pharmacist")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].status, "open")
        # after a logout, the next login opens a fresh session
        h2 = {"Authorization": f"Bearer {b2['access_token']}"}
        r = self.c.post("/api/auth/logout", headers=h2)
        self.assertEqual(r.status_code, 200, r.text)
        b3, _ = self.login("pharmacist")
        rows = session_rows("pharmacist")
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].status, "closed")
        self.assertEqual(rows[1].status, "open")
        self.assertEqual(rows[1].id, b3["session"]["id"])

    def test_03_login_on_other_device_closes_the_first(self):
        # lane A (login_session): one person never counts on two devices at the same time
        self.login("assistant")
        self.login("assistant", device="tablet-2")
        rows = session_rows("assistant")
        self.assertEqual(len(rows), 2)
        states = {r.device_id: r.status for r in rows}
        self.assertEqual(states.get("default"), "closed",
                         "the old device's session must close when the person logs in elsewhere")
        self.assertEqual(states.get("tablet-2"), "open")

    def test_04_two_users_overlap_on_one_device(self):
        _, hcash = self.login("cashier")
        self.login("pharmacist")
        # both sessions are open at the same time
        self.assertTrue(any(s.status == "open" for s in session_rows("cashier")))
        self.assertTrue(any(s.status == "open" for s in session_rows("pharmacist")))
        # and both tokens keep working (the device stays usable)
        r = self.c.get("/api/auth/me", headers=hcash)
        self.assertEqual(r.status_code, 200, r.text)

    def test_05_logout_closes_session_and_kills_token(self):
        _, h = self.login("delivery")
        r = self.c.post("/api/auth/logout", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("status"), "closed")
        row = [s for s in session_rows("delivery") if s.status == "closed"][-1]
        self.assertEqual(row.end_reason, "logout")
        self.assertIn("SESSION_CLOSED", audit_actions("SESSION"))
        # the token of a closed session is dead
        r = self.c.get("/api/auth/me", headers=h)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertIn("session_closed", r.text)
        # logout is safe to call twice (lane A: 200 already_closed)
        r2 = self.c.post("/api/auth/logout", headers=h)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json().get("status"), "already_closed")

    def test_06_attendance_row_mirrors_session(self):
        _, h = self.login("cashier")
        sid = sec.decode_token(h["Authorization"][7:])["sid"]
        r = self.c.post("/api/auth/logout", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        rows = [a for a in self.attendance_rows("cashier") if a.session_id == sid]
        self.assertEqual(len(rows), 1, "one attendance row per session segment")
        a = rows[0]
        self.assertEqual(a.source, "session")
        self.assertIsNotNone(a.check_in)
        self.assertIsNotNone(a.check_out, "closed session must produce a closed attendance row")
        self.assertGreaterEqual((a.check_out - a.check_in).total_seconds(), 0)

    # -- lock / unlock ---------------------------------------------------
    def test_07_lock_closes_counted_time_and_rejects_token(self):
        _, h = self.login("pharmacist")
        self.backdate_session("pharmacist", started_at=clock.now() - timedelta(minutes=30))
        last_activity = (clock.now() - timedelta(minutes=5)).isoformat()
        r = self.c.post("/api/sessions/lock", json={"last_activity_at": last_activity}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        row = [s for s in session_rows("pharmacist") if s.status == "locked"][-1]
        self.assertEqual(row.end_reason, "lock")
        # counted_end = last_activity + grace (2 minutes)
        expected = datetime.fromisoformat(last_activity) + timedelta(minutes=2)
        self.assertIsNotNone(row.counted_end)
        self.assertLess(abs((row.counted_end - expected).total_seconds()), 5)
        # locked token is rejected with the specific code
        r = self.c.get("/api/auth/me", headers=h)
        self.assertEqual(r.status_code, 401, r.text)
        self.assertIn("session_locked", r.text)
        self.assertIn("SESSION_LOCKED", audit_actions("SESSION"))

    def test_08_unlock_with_password_starts_new_session(self):
        _, h = self.login("cashier")
        self.c.post("/api/sessions/lock", json={}, headers=h)
        # unlock needs the locked session's token as Bearer (lane A)
        r = self.c.post(
            "/api/sessions/unlock",
            json={"username": USERS["cashier"][0], "password": USERS["cashier"][1]},
            headers=h,
        )
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("access_token", body)
        self.assertIn("session", body)
        h2 = {"Authorization": f"Bearer {body['access_token']}"}
        r = self.c.get("/api/auth/me", headers=h2)
        self.assertEqual(r.status_code, 200, r.text)
        rows = session_rows("cashier")
        self.assertEqual(rows[-1].start_reason, "unlock")
        self.assertEqual(rows[-1].status, "open")
        self.assertIn("SESSION_UNLOCKED", audit_actions("SESSION"))

    def test_09_unlock_wrong_password_rejected(self):
        _, h = self.login("assistant")
        self.c.post("/api/sessions/lock", json={}, headers=h)
        r = self.c.post(
            "/api/sessions/unlock",
            json={"username": USERS["assistant"][0], "password": "wrong-password"},
            headers=h,
        )
        self.assertIn(r.status_code, (400, 401, 403), r.text)
        # still locked: the old token stays dead
        r = self.c.get("/api/auth/me", headers=h)
        self.assertEqual(r.status_code, 401, r.text)
        # and someone else's username on this lock screen is refused
        r = self.c.post(
            "/api/sessions/unlock",
            json={"username": USERS["cashier"][0], "password": USERS["cashier"][1]},
            headers=h,
        )
        self.assertEqual(r.status_code, 403, r.text)

    # -- idle / forgotten ------------------------------------------------
    def test_10_idle_sweeper_closes_and_stops_counting_at_grace(self):
        _, h = self.login("pharmacist")
        last_activity = clock.now() - timedelta(minutes=30)
        sid = self.backdate_session(
            "pharmacist",
            started_at=clock.now() - timedelta(minutes=45),
            last_activity_at=last_activity,
        )
        # any sessions endpoint triggers the lazy sweeper
        _, hadmin = self.login("admin")
        r = self.c.get("/api/sessions/current", headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        WorkSession = _work_session_cls()
        db = SessionLocal()
        try:
            row = db.query(WorkSession).filter(WorkSession.id == sid).first()
            self.assertEqual(row.status, "closed")
            self.assertEqual(row.end_reason, "idle_timeout")
            expected = last_activity + timedelta(minutes=2)
            self.assertLess(abs((row.counted_end - expected).total_seconds()), 5,
                            "idle close counts until last activity + grace, not until the sweep")
        finally:
            db.close()
        self.assertIn("SESSION_AUTO_CLOSED", audit_actions("SESSION"))

    def test_10b_timer_sweep_closes_idle_sessions_without_any_api_call(self):
        _, h = self.login("assistant")
        last_activity = clock.now() - timedelta(minutes=30)
        sid = self.backdate_session("assistant", started_at=clock.now() - timedelta(minutes=45), last_activity_at=last_activity)
        from app.modules.auth.sessions import run_sweep_once
        self.assertGreaterEqual(run_sweep_once(), 1)
        WorkSession = _work_session_cls()
        db = SessionLocal()
        try:
            row = db.query(WorkSession).filter(WorkSession.id == sid).first()
            self.assertEqual((row.status, row.end_reason), ("closed", "idle_timeout"))
            self.assertLess(abs((row.counted_end - (last_activity + timedelta(minutes=2))).total_seconds()), 5)
        finally:
            db.close()
        self.assertEqual(run_sweep_once(), 0)  # nothing left, second run is a no-op

    def test_11_forgotten_session_needs_review(self):
        _, h = self.login("cashier")
        # lane A: forgotten = quiet past the idle limit AND older than max hours
        # (a session kept warm by heartbeats is never forgotten)
        last_activity = clock.now() - timedelta(hours=15, minutes=30)
        sid = self.backdate_session(
            "cashier",
            started_at=clock.now() - timedelta(hours=16),
            last_activity_at=last_activity,
        )
        _, hadmin = self.login("admin")
        self.c.get("/api/sessions/current", headers=hadmin)
        WorkSession = _work_session_cls()
        db = SessionLocal()
        try:
            row = db.query(WorkSession).filter(WorkSession.id == sid).first()
            self.assertEqual(row.status, "closed")
            self.assertEqual(row.end_reason, "forgotten",
                             "quiet AND older than max hours = forgotten, not plain idle")
            self.assertTrue(row.needs_review, "forgotten logout must be flagged for owner review")
            expected = last_activity + timedelta(minutes=2)
            self.assertLess(abs((row.counted_end - expected).total_seconds()), 5,
                            "forgotten counts until last activity + grace")
        finally:
            db.close()

    # -- midnight crossing ----------------------------------------------
    def test_12_session_crossing_midnight_gives_one_row_per_day(self):
        # helper-level (deterministic): an open session started yesterday is
        # mirrored as one attendance row per calendar day, clipped at midnight
        s = _sessions_mod()
        WorkSession = _work_session_cls()
        yesterday = clock.today() - timedelta(days=1)
        start = datetime.combine(yesterday, time(22, 0))
        midnight = datetime.combine(clock.today(), time(0, 0))
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "delivery").first()
            ws = WorkSession(
                user_id=u.id,
                branch_id=u.branch_id,
                device_id="default",
                started_at=start,
                last_activity_at=clock.now(),
                status="open",
                start_reason="login",
            )
            db.add(ws)
            db.commit()
            db.refresh(ws)
            s.sync_attendance(db, ws)
            db.commit()
            rows = (
                db.query(Attendance)
                .filter(Attendance.session_id == ws.id)
                .order_by(Attendance.work_date)
                .all()
            )
            self.assertEqual(len(rows), 2, "one attendance row per calendar day")
            day1, day2 = rows
            self.assertEqual(day1.work_date, yesterday)
            self.assertEqual(day2.work_date, clock.today())
            self.assertEqual(day1.check_in, start)
            # lane A: exclusive boundary at 00:00:00 of the next day
            self.assertEqual(day1.check_out, midnight)
            self.assertEqual(day2.check_in, midnight)
            self.assertIsNone(day2.check_out, "today's segment is still open")
            for a in rows:
                self.assertEqual(a.source, "session")
            # cleanup: close the session so later tests are not affected
            s.close_session(db, ws, "logout")
            db.commit()
        finally:
            db.close()

    def test_12b_closed_session_ending_at_midnight_has_no_zero_length_row(self):
        # helper-level: a session whose counted_end lands exactly on 00:00:00
        # must NOT emit a spurious zero-length attendance row for the next day
        # (it would inflate days_worked in the attendance report)
        s = _sessions_mod()
        WorkSession = _work_session_cls()
        yesterday = clock.today() - timedelta(days=1)
        midnight = datetime.combine(clock.today(), time(0, 0))
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "pharmacist").first()
            ws = WorkSession(
                user_id=u.id,
                branch_id=u.branch_id,
                device_id="default",
                started_at=datetime.combine(yesterday, time(22, 0)),
                last_activity_at=midnight - timedelta(minutes=5),
                ended_at=midnight,
                counted_end=midnight,
                status="closed",
                start_reason="login",
                end_reason="logout",
            )
            db.add(ws)
            db.commit()
            db.refresh(ws)
            s.sync_attendance(db, ws)
            db.commit()
            rows = (
                db.query(Attendance)
                .filter(Attendance.session_id == ws.id)
                .order_by(Attendance.work_date)
                .all()
            )
            self.assertEqual(
                len(rows), 1,
                "session ending exactly at midnight must not emit a zero-length row for the next day: "
                + str([(r.work_date.isoformat(), r.check_in.isoformat(), r.check_out.isoformat() if r.check_out else None) for r in rows]),
            )
            self.assertEqual(rows[0].work_date, yesterday)
            self.assertEqual(rows[0].check_out, midnight)
        finally:
            db.close()

    # -- manual rows and toggle -----------------------------------------
    def test_13_manual_attendance_rows_survive_sync(self):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "assistant").first()
            manual = Attendance(
                user_id=u.id,
                branch_id=u.branch_id,
                work_date=clock.today() - timedelta(days=3),
                check_in=datetime.combine(clock.today() - timedelta(days=3), time(9, 0)),
                check_out=datetime.combine(clock.today() - timedelta(days=3), time(17, 0)),
                source="manual",
            )
            db.add(manual)
            db.commit()
            mid = manual.id
        finally:
            db.close()
        # force sync activity: a full login/logout cycle for someone else
        _, h = self.login("cashier")
        self.c.post("/api/auth/logout", headers=h)
        db = SessionLocal()
        try:
            row = db.query(Attendance).filter(Attendance.id == mid).first()
            self.assertEqual(row.source, "manual")
            self.assertEqual(row.check_in.time(), time(9, 0))
            self.assertEqual(row.check_out.time(), time(17, 0))
        finally:
            db.close()

    def test_14_manual_toggle_rejected_in_shared_mode(self):
        _, h = self.login("pharmacist")
        r = self.c.post("/api/attendance/toggle", headers=h)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("attendance_managed_by_sessions", r.text)

    def test_15_put_attendance_on_session_row_is_409(self):
        _, h = self.login("cashier")
        sid = sec.decode_token(h["Authorization"][7:])["sid"]
        self.c.post("/api/auth/logout", headers=h)
        rows = [a for a in self.attendance_rows("cashier") if a.session_id == sid]
        self.assertEqual(len(rows), 1)
        _, hadmin = self.login("admin")
        r = self.c.put(
            f"/api/attendance/{rows[0].id}",
            json={"check_in": clock.now().isoformat(), "check_out": clock.now().isoformat()},
            headers=hadmin,
        )
        self.assertEqual(r.status_code, 409, r.text)

    # -- sessions API scoping -------------------------------------------
    def test_16_sessions_list_scoping(self):
        self.login("cashier")
        self.login("pharmacist")
        _, hadmin = self.login("admin")
        _, hshift = self.login("shift")
        _, hdel = self.login("delivery")
        # lane A: the response shape is {sessions: [...], total_minutes}
        r = self.c.get("/api/sessions", headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("sessions", body)
        self.assertIn("total_minutes", body)
        all_users = {row.get("user_id") for row in body["sessions"]}
        self.assertGreaterEqual(len(all_users), 3, "owner sees everyone's sessions")
        r = self.c.get("/api/sessions", headers=hshift)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.get("/api/sessions", headers=hdel)
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()["sessions"]
        self.assertTrue(rows, "delivery sees its own sessions")
        self.assertEqual({row["user_id"] for row in rows}, {user_id("delivery")},
                         "delivery sees only its own hours")

    def test_17_current_visibility(self):
        self.login("cashier")
        _, hdel = self.login("delivery")
        _, hadmin = self.login("admin")
        r = self.c.get("/api/sessions/current", headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertIn("on_now", body)
        self.assertGreaterEqual(len(body["on_now"]), 2, "owner sees who is on now")
        r = self.c.get("/api/sessions/current", headers=hdel)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        ids = {p.get("user_id") for p in body.get("on_now", [])}
        self.assertEqual(ids, {user_id("delivery")}, "delivery sees only itself on now")

    def test_18_owner_closes_forgotten_session_with_correction(self):
        # lanes decided: the correction endpoint is E's POST /api/sessions/{id}/correct
        _, h = self.login("assistant")
        sid = self.backdate_session(
            "assistant",
            started_at=clock.now() - timedelta(hours=16),
            last_activity_at=clock.now() - timedelta(hours=15, minutes=30),
        )
        _, hadmin = self.login("admin")
        self.c.get("/api/sessions/current", headers=hadmin)  # sweep -> forgotten
        ended = (clock.now() - timedelta(hours=7)).isoformat()
        r = self.c.post(f"/api/sessions/{sid}/correct", json={"ended_at": ended, "reason": "forgot to log out"}, headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        WorkSession = _work_session_cls()
        db = SessionLocal()
        try:
            row = db.query(WorkSession).filter(WorkSession.id == sid).first()
            self.assertEqual(row.status, "closed")
            self.assertFalse(row.needs_review, "correction clears the review flag")
        finally:
            db.close()
        self.assertIn("SESSION_CORRECTED", audit_actions("SESSION"))
        # correction without a reason is refused
        _, h2 = self.login("pharmacist")
        sid2 = sec.decode_token(h2["Authorization"][7:])["sid"]
        r = self.c.post(f"/api/sessions/{sid2}/correct", json={"ended_at": ended}, headers=hadmin)
        self.assertIn(r.status_code, (400, 422), r.text)

    def test_19_close_session_forbidden_for_plain_roles(self):
        _, h = self.login("cashier")
        sid = sec.decode_token(h["Authorization"][7:])["sid"]
        _, hdel = self.login("delivery")
        r = self.c.post(
            f"/api/sessions/{sid}/correct",
            json={"ended_at": clock.now().isoformat(), "reason": "not allowed"},
            headers=hdel,
        )
        self.assertEqual(r.status_code, 403, r.text)
        # decided: shift manager CAN correct (owner + shift manager)
        _, hshift = self.login("shift")
        r = self.c.post(
            f"/api/sessions/{sid}/correct",
            json={"ended_at": clock.now().isoformat(), "reason": "manager fix"},
            headers=hshift,
        )
        self.assertEqual(r.status_code, 200, r.text)

    # -- payroll compatibility ------------------------------------------
    def test_20_session_hours_feed_my_attendance_and_payroll_export(self):
        s = _sessions_mod()
        WorkSession = _work_session_cls()
        today = clock.today()
        y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        day = date(y, m, 15)
        uid = user_id("cashier")
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.id == uid).first()
            ws = WorkSession(
                user_id=u.id,
                branch_id=u.branch_id,
                device_id="default",
                started_at=datetime.combine(day, time(9, 0)),
                last_activity_at=datetime.combine(day, time(17, 0)),
                ended_at=datetime.combine(day, time(17, 0)),
                counted_end=datetime.combine(day, time(17, 0)),
                status="closed",
                start_reason="login",
                end_reason="logout",
            )
            db.add(ws)
            db.commit()
            db.refresh(ws)
            s.sync_attendance(db, ws)
            db.commit()
        finally:
            db.close()
        month = f"{y:04d}-{m:02d}"
        _, hcash = self.login("cashier")
        r = self.c.get(f"/api/attendance/me?month={month}", headers=hcash)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["total_hours"], 8.0, delta=0.05,
                               msg="session-derived rows must sum into my hours")
        _, hadmin = self.login("admin")
        r = self.c.get(f"/api/reports/export?report_type=attendance&fmt=xlsx&month={month}", headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            r.headers["content-type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertGreater(len(r.content), 1000)
        r = self.c.get(f"/api/attendance/report?month={month}", headers=hadmin)
        self.assertEqual(r.status_code, 200, r.text)
        emps = r.json().get("employees", [])
        me = next((e for e in emps if e.get("name_en") or e.get("name_ar")), None)
        self.assertIsNotNone(me)

    # -- sale attribution (lane D, through the real login flow) ----------
    def test_19b_sale_is_stamped_with_the_real_session_and_mismatch_refused(self):
        from app.models import Medicine, MedicineBatch, Sale

        body, h = self.login("cashier")
        sid = body["session"]["id"]
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.username == "cashier").first()
            branch = u.branch_id
            b = (
                db.query(MedicineBatch)
                .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                .filter(
                    MedicineBatch.branch_id == branch,
                    MedicineBatch.status == "active",
                    MedicineBatch.quantity > 5,
                    MedicineBatch.expiry_date > clock.today(),
                    Medicine.requires_prescription == False,  # noqa: E712
                )
                .first()
            )
            mid = b.medicine_id
        finally:
            db.close()
        # Open the drawer on a different device so the cashier's live session stays active.
        _shift_info, shift_headers = self.login("shift", device="drawer-terminal")
        opened = self.c.post(
            "/api/shifts/open",
            json={"branch_id": branch, "opening_cash": 0},
            headers=shift_headers,
        )
        self.assertEqual(opened.status_code, 200, opened.text)

        sale_body = {
            "branch_id": branch,
            "items": [{"medicine_id": mid, "quantity": 1, "unit": "box"}],
            "payment_method": "cash",
            "amount_paid": 100000,
        }
        # a stale screen showing someone else is refused and audited
        r = self.c.post("/api/sales", json=sale_body, headers={**h, "X-Active-User-Id": str(user_id("admin"))})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertIn("active_user_mismatch", r.text)
        # a clean write carries the session id of the logged-in person
        r = self.c.post("/api/sales", json=sale_body, headers={**h, "X-Active-User-Id": str(user_id("cashier"))})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            sale = db.query(Sale).get(r.json()["id"])
            self.assertEqual(sale.session_id, sid, "sale must be stamped with the cashier's session")
        finally:
            db.close()

    # -- mode gating -----------------------------------------------------
    def test_21_mode_off_keeps_old_behaviour(self):
        set_setting("shared_device_mode", "false")
        try:
            u, p = USERS["cashier"]
            r = self.c.post("/api/auth/login", json={"username": u, "password": p})
            self.assertEqual(r.status_code, 200, r.text)
            body = r.json()
            self.assertIsNone(body.get("session"), "no session when the mode is off")
            payload = sec.decode_token(body["access_token"])
            self.assertIsNone(payload.get("sid"), "no sid claim when the mode is off")
            h = {"Authorization": f"Bearer {body['access_token']}"}
            r = self.c.post("/api/attendance/toggle", headers=h)
            self.assertEqual(r.status_code, 200, "manual toggle still works with the mode off")
            # token without sid keeps working after the mode flips on
            set_setting("shared_device_mode", "true")
            r = self.c.get("/api/auth/me", headers=h)
            self.assertEqual(r.status_code, 200, r.text)
        finally:
            set_setting("shared_device_mode", "true")


if __name__ == "__main__":
    unittest.main()
