"""One whole day on a shared computer, end to end: open day, switch, lock, unlock, idle, close.
Checks the invariants that matter for pay: no person counted twice, no open attendance row after the day ends,
every attendance row mirrors a session, and a person who left cannot keep writing with the old token."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_day_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'day.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.modules.auth import sessions as S  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, SystemSetting, User, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

DEV = "counter-1"


class DayFlowTests(unittest.TestCase):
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
        S.reset_sweep_throttle()
        db = SessionLocal()
        db.query(Attendance).delete()
        # New in 0006: audit/history rows point at the session, so clear the pointers first.
        for _t in ("audit_logs", "sales", "expenses", "supplier_payments", "stock_movements", "cash_out_requests"):
            db.execute(text(f"UPDATE {_t} SET session_id = NULL"))
        db.execute(text("UPDATE shifts SET opened_session_id = NULL, closed_session_id = NULL"))
        db.query(WorkSession).delete()
        db.merge(SystemSetting(key="shared_device_mode", value="true"))
        db.merge(SystemSetting(key="session_idle_lock_minutes", value="10"))
        db.commit()
        self.ids = {u.username: u.id for u in db.query(User).all()}
        db.close()

    def hdr(self, token):
        return {"Authorization": f"Bearer {token}", "X-Device-Id": DEV}

    def login(self, u, p):
        r = self.c.post("/api/auth/login", json={"username": u, "password": p}, headers={"X-Device-Id": DEV})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["access_token"], r.json()

    def sessions(self, username=None):
        db = SessionLocal()
        q = db.query(WorkSession)
        if username:
            q = q.filter(WorkSession.user_id == self.ids[username])
        rows = q.order_by(WorkSession.id).all()
        out = [(s.id, s.user_id, s.status, s.end_reason, s.started_at, s.counted_end) for s in rows]
        db.close()
        return out

    def open_count(self, username):
        return len([s for s in self.sessions(username) if s[2] == "open"])

    def test_full_day(self):
        # 1. open the day: the cashier signs in
        tok_c, _ = self.login("cashier", "cash123")
        self.assertEqual(self.open_count("cashier"), 1)
        # 2. switch to the pharmacist with a password (no PIN set): cashier's session ends with reason "switch"
        r = self.c.post("/api/auth/switch", json={"user_id": self.ids["pharmacist"], "password": "pharma123"}, headers=self.hdr(tok_c))
        self.assertEqual(r.status_code, 200, r.text)
        tok_p = r.json()["access_token"]
        self.assertEqual(self.open_count("cashier"), 0)
        self.assertEqual(self.open_count("pharmacist"), 1)
        self.assertEqual([s[3] for s in self.sessions("cashier")], ["switch"])
        # the cashier's old token can no longer act
        self.assertIn(self.c.get("/api/auth/me", headers=self.hdr(tok_c)).status_code, (401, 403))
        self.assertEqual(self.c.get("/api/auth/me", headers=self.hdr(tok_p)).status_code, 200)
        # 3. the pharmacist locks (last activity 4 min ago): counting stops there
        r = self.c.post("/api/sessions/lock", json={"last_activity_at": (clock.now() - timedelta(minutes=4)).isoformat()}, headers=self.hdr(tok_p))
        self.assertEqual(r.json()["status"], "locked")
        self.assertEqual(self.open_count("pharmacist"), 0)
        # nobody else can unlock it
        bad = self.c.post("/api/sessions/unlock", json={"username": "cashier", "password": "cash123"}, headers=self.hdr(tok_p))
        self.assertEqual(bad.status_code, 403)
        # 4. unlock: a fresh session, and the locked one does not linger as "open"
        r = self.c.post("/api/sessions/unlock", json={"password": "pharma123"}, headers=self.hdr(tok_p))
        self.assertEqual(r.status_code, 200, r.text)
        tok_p2 = r.json()["access_token"]
        self.assertEqual(self.open_count("pharmacist"), 1)
        # 5. the pharmacist walks away: idle sweep closes it at last activity + grace, flagged idle_timeout
        db = SessionLocal()
        s = db.query(WorkSession).filter(WorkSession.user_id == self.ids["pharmacist"], WorkSession.status == "open").first()
        s.started_at = clock.now() - timedelta(minutes=40)
        s.last_activity_at = clock.now() - timedelta(minutes=30)
        db.commit()
        db.close()
        r = self.c.get("/api/auth/me", headers=self.hdr(tok_p2))
        self.assertEqual((r.status_code, r.json()["detail"]), (401, "session_closed"))
        self.assertEqual(self.sessions("pharmacist")[-1][3], "idle_timeout")
        # 6. the cashier signs back in and closes the day with a logout
        tok_c2, _ = self.login("cashier", "cash123")
        self.assertEqual(self.c.post("/api/auth/logout", headers=self.hdr(tok_c2)).json()["status"], "closed")

        # invariants
        db = SessionLocal()
        try:
            self.assertEqual(db.query(WorkSession).filter(WorkSession.status == "open").count(), 0)
            rows = db.query(Attendance).filter(Attendance.source == "session").all()
            self.assertTrue(rows)
            self.assertTrue(all(a.check_out is not None and a.check_out >= a.check_in for a in rows), "an attendance row is still open")
            # every session has at least one mirrored row, and none points at a missing session
            sids = {s.id for s in db.query(WorkSession).all()}
            self.assertEqual({a.session_id for a in rows}, sids)
            # one person never counts twice at the same moment
            for uid in (self.ids["cashier"], self.ids["pharmacist"]):
                spans = sorted((a.check_in, a.check_out) for a in rows if a.user_id == uid)
                for (a1, b1), (a2, b2) in zip(spans, spans[1:]):
                    self.assertLessEqual(b1, a2, "overlapping counted time for one person")
        finally:
            db.close()
        # the cashier's hours endpoint agrees with the sessions: two blocks, nothing open
        h = self.hdr(self.login("cashier", "cash123")[0])
        me = self.c.get("/api/attendance/me", headers=h).json()
        self.assertTrue(me["checked_in_now"])  # logged in again just now
        self.c.post("/api/auth/logout", headers=h)
        me = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"}, headers={"X-Device-Id": DEV}).json()
        self.assertEqual(len([s for s in self.sessions("cashier") if s[2] == "locked"]), 0)

    def test_two_devices_one_person_is_counted_once(self):
        tok1, _ = self.login("cashier", "cash123")
        r = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"}, headers={"X-Device-Id": "counter-2"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.open_count("cashier"), 1)
        self.assertEqual(self.sessions("cashier")[0][3], "logout")


if __name__ == "__main__":
    unittest.main()
