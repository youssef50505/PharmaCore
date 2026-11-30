"""Lane E: hours per person per day from sessions, overlap with manual rows, forgotten-logout correction."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shrs_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'shrs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, AuditLog, SystemSetting, User, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.auth import sessions as S  # noqa: E402
from app.core import clock
from support import login_headers  # noqa: E402


class SessionHoursTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.merge(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
            cls.cashier = db.query(User).filter(User.username == "cashier").first().id
            cls.admin = db.query(User).filter(User.role == "admin").first().id
            cls.day = clock.today() - timedelta(days=2)
            d = cls.day
            c = db.get(User, cls.cashier)
            a = db.get(User, cls.admin)
            # cashier: two sessions on the same day with a break: 09-11 and 13-14:30 = 3.5h
            s1 = S.open_session(db, c, "pc1", now=datetime.combine(d, time(9, 0)))
            S.close_session(db, s1, "logout", at=datetime.combine(d, time(11, 0)))
            s2 = S.open_session(db, c, "pc1", reason="unlock", now=datetime.combine(d, time(13, 0)))
            S.close_session(db, s2, "logout", at=datetime.combine(d, time(14, 30)))
            # a manual row overlapping the second session by 30 min (14:00-15:00): union adds only 30 min
            db.add(Attendance(user_id=cls.cashier, branch_id=c.branch_id, work_date=d,
                              check_in=datetime.combine(d, time(14, 0)), check_out=datetime.combine(d, time(15, 0)), source="manual"))
            # admin: forgotten session, auto-closed and flagged
            s3 = S.open_session(db, a, "pc1", now=datetime.combine(d, time(8, 0)))
            S.close_session(db, s3, "forgotten", at=datetime.combine(d, time(23, 0)), counted_end=datetime.combine(d, time(8, 12)), needs_review=True)
            db.commit()
            cls.forgot_id = s3.id
            cls.s2_id = s2.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _daily(self, who, **q):
        month = self.day.strftime("%Y-%m")
        return self.c.get("/api/attendance/daily", params={"month": month, **q}, headers=self.h[who])

    def test_daily_hours_split_and_union(self):
        r = self._daily("admin")
        self.assertEqual(r.status_code, 200, r.text)
        rows = [x for x in r.json()["days"] if x["user_id"] == self.cashier and x["work_date"] == self.day.isoformat()]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["session_hours"], 3.5)
        self.assertEqual(row["manual_hours"], 1.0)
        self.assertEqual(row["overlap_hours"], 0.5)
        self.assertEqual(row["hours"], 4.0)  # union, overlap not counted twice
        self.assertEqual(row["sessions"], 2)
        self.assertTrue(row["has_overlap"])

    def test_scope_cashier_sees_only_self(self):
        r = self._daily("cashier")
        self.assertEqual(r.status_code, 200)
        self.assertEqual({x["user_id"] for x in r.json()["days"]}, {self.cashier})
        self.assertEqual(self._daily("cashier", user_id=self.admin).status_code, 403)
        self.assertEqual(self._daily("cashier", user_id=self.cashier).status_code, 200)

    def test_shift_manager_can_review_and_correct(self):
        r = self.c.get("/api/attendance/review", headers=self.h["shift"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._daily("shift").status_code, 200)

    def test_review_list_and_permission(self):
        r = self.c.get("/api/attendance/review", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["id"] for x in r.json()], [self.forgot_id])
        self.assertEqual(r.json()[0]["counted_hours"], 0.2)
        self.assertEqual(self.c.get("/api/attendance/review", headers=self.h["cashier"]).status_code, 403)

    def test_y_locked_payroll_month_blocks_a_correction(self):
        from app.models import PayrollMonthLock
        month = self.day.strftime("%Y-%m")
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month=month, locked_by=self.admin, note="t"))
            db.commit()
        finally:
            db.close()
        end = datetime.combine(self.day, time(8, 30)).isoformat()
        r = self.c.post(f"/api/sessions/{self.forgot_id}/correct", json={"ended_at": end, "reason": "locked month"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 409, r.text)
        db = SessionLocal()
        try:
            db.query(PayrollMonthLock).filter(PayrollMonthLock.month == month).delete()
            db.commit()
        finally:
            db.close()

    def test_z_correct_forgotten_logout(self):
        end = datetime.combine(self.day, time(16, 0)).isoformat()
        # cashier cannot
        r = self.c.post(f"/api/sessions/{self.forgot_id}/correct", json={"ended_at": end, "reason": "نسي الخروج"}, headers=self.h["cashier"])
        self.assertEqual(r.status_code, 403)
        # reason required
        r = self.c.post(f"/api/sessions/{self.forgot_id}/correct", json={"ended_at": end, "reason": "x"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)
        # future refused, before start refused
        fut = (clock.now() + timedelta(days=1)).isoformat()
        self.assertEqual(self.c.post(f"/api/sessions/{self.forgot_id}/correct", json={"ended_at": fut, "reason": "test ok"}, headers=self.h["admin"]).status_code, 400)
        early = datetime.combine(self.day, time(7, 0)).isoformat()
        self.assertEqual(self.c.post(f"/api/sessions/{self.forgot_id}/correct", json={"ended_at": early, "reason": "test ok"}, headers=self.h["admin"]).status_code, 400)
        r = self.c.post(f"/api/sessions/{self.forgot_id}/correct", json={"ended_at": end, "reason": "نسي يسجل خروج"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["hours"], 8.0)
        self.assertFalse(r.json()["needs_review"])
        db = SessionLocal()
        try:
            s = db.get(WorkSession, self.forgot_id)
            self.assertEqual(s.counted_end, datetime.combine(self.day, time(16, 0)))
            self.assertEqual(db.query(Attendance).filter(Attendance.session_id == s.id).one().check_out, s.counted_end)
            log = db.query(AuditLog).filter(AuditLog.action == "SESSION_CORRECTED", AuditLog.entity_id == str(s.id)).first()
            self.assertIsNotNone(log)
            self.assertIn("نسي يسجل خروج", log.details)
        finally:
            db.close()
        self.assertEqual(self.c.get("/api/attendance/review", headers=self.h["admin"]).json(), [])

    def test_z_correct_rejects_overlap_with_same_user_other_session(self):
        # s2 is 13:00-14:30; extending the cashier's session 1 (09-11) past 13:30 would overlap it
        db = SessionLocal()
        try:
            s1 = db.query(WorkSession).filter(WorkSession.user_id == self.cashier).order_by(WorkSession.id).first()
            sid = s1.id
        finally:
            db.close()
        end = datetime.combine(self.day, time(13, 30)).isoformat()
        r = self.c.post(f"/api/sessions/{sid}/correct", json={"ended_at": end, "reason": "غلط في الوقت"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 409, r.text)


if __name__ == "__main__":
    unittest.main()


class OnNowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.merge(SystemSetting(key="shared_device_mode", value="true"))
            db.commit()
            c = db.query(User).filter(User.username == "cashier").first()
            cls.cashier = c.id
            now = clock.now()
            ses = S.open_session(db, c, "pc1", now=now - timedelta(minutes=90))
            ses.last_activity_at = now - timedelta(minutes=1)  # active, so the idle sweep leaves it open
            # a person on the old manual check-in (no session) is listed too, flagged manual
            ph = db.query(User).filter(User.role == "pharmacist").first()
            cls.pharm = ph.id
            db.add(Attendance(user_id=ph.id, branch_id=ph.branch_id, work_date=clock.today(),
                              check_in=now - timedelta(minutes=30), source="manual"))
            db.add(Attendance(user_id=ph.id, branch_id=ph.branch_id, work_date=clock.today(),
                              check_in=now - timedelta(minutes=10), source="manual"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p}, headers={"X-Device-Id": "pc1"})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_on_now_for_owner(self):
        r = self.c.get("/api/attendance/on-now", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        d = r.json()
        self.assertTrue(d["mode"])
        by = {x["user_id"]: x for x in d["on_now"]}
        self.assertEqual(by[self.cashier]["source"], "session")
        self.assertAlmostEqual(by[self.cashier]["minutes_so_far"], 90, delta=2)
        self.assertEqual(by[self.pharm]["source"], "manual")
        self.assertEqual(d["count"], len(d["on_now"]))
        self.assertEqual(len(by), len(d["on_now"]))  # one line per person

    def test_on_now_denied_for_cashier(self):
        self.assertEqual(self.c.get("/api/attendance/on-now", headers=self.h["cashier"]).status_code, 403)


class ReportUnionTests(unittest.TestCase):
    def test_report_does_not_double_count_overlapping_manual_and_session(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            db.commit()
            u = db.query(User).filter(User.username == "cashier").first()
            d = clock.today().replace(day=1)
            if d == clock.today():
                d = (d - timedelta(days=1)).replace(day=1)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, source="session",
                              check_in=datetime.combine(d, time(9, 0)), check_out=datetime.combine(d, time(13, 0))))
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, source="manual",
                              check_in=datetime.combine(d, time(12, 0)), check_out=datetime.combine(d, time(14, 0))))
            db.commit()
            from app.modules.hr.api.attendance_report import build_report
            admin = db.query(User).filter(User.role == "admin").first()
            rep = build_report(db, admin, d.strftime("%Y-%m"), None, 10)
            emp = [e for e in rep["employees"] if e["user_id"] == u.id][0]
            self.assertEqual(emp["hours"], 5.0)
            self.assertEqual((emp["session_hours"], emp["manual_hours"], emp["needs_review_count"]), (4.0, 2.0, 0))  # 09-14 union, not 4 + 2
        finally:
            db.close()


class AttendancePdfLayoutTests(unittest.TestCase):
    def test_wide_attendance_pdf_is_landscape_and_narrow_reports_stay_portrait(self):
        from app.shared.services import build_pdf_report
        wide = build_pdf_report("t", "s", [f"h{i}" for i in range(14)], [["x"] * 14], lang="ar")
        narrow = build_pdf_report("t", "s", ["a", "b", "c"], [["x"] * 3], lang="ar")
        import re
        def box(b):
            m = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)", b)
            return float(m.group(1)), float(m.group(2))
        w, h = box(wide)
        self.assertGreater(w, h)
        w, h = box(narrow)
        self.assertLess(w, h)
