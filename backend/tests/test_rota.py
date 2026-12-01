"""Weekly shift rota: owner edits, employees read their own, overlap conflicts, day-off and leave warnings, audit."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rota_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rota.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, AuditLog, Leave, RotaEntry, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock
from support import login_headers  # noqa: E402


def _xlsx_text(data: bytes) -> bytes:
    import io
    import zipfile
    z = zipfile.ZipFile(io.BytesIO(data))
    return b"".join(z.read(n) for n in z.namelist() if n.endswith(".xml"))


class RotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.cashier = db.query(User).filter(User.username == "cashier").first().id
            cls.pharm = db.query(User).filter(User.username == "pharmacist").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        db.query(RotaEntry).delete()
        db.query(Leave).delete()
        db.commit()
        db.close()

    def add(self, user, weekday, s, e, expect=200, who="admin"):
        r = self.c.post("/api/rota", json={"user_id": user, "weekday": weekday, "start_time": s, "end_time": e}, headers=self.h[who])
        self.assertEqual(r.status_code, expect, r.text)
        return r.json()

    def test_owner_only_write_and_employee_reads_only_own(self):
        self.add(self.cashier, 0, "09:00", "17:00")
        self.add(self.pharm, 0, "09:00", "17:00")
        self.add(self.cashier, 1, "09:00", "17:00", expect=403, who="cashier")
        self.assertEqual(self.c.get("/api/rota", headers=self.h["cashier"]).status_code, 403)
        mine = self.c.get("/api/rota/mine", headers=self.h["cashier"]).json()["entries"]
        self.assertEqual({e["user_id"] for e in mine}, {self.cashier})
        allrows = self.c.get("/api/rota", headers=self.h["admin"]).json()["entries"]
        self.assertEqual({e["user_id"] for e in allrows}, {self.cashier, self.pharm})
        self.assertEqual(self.c.get("/api/rota/mine").status_code, 401)

    def test_overlap_is_rejected_but_touching_and_other_people_are_fine(self):
        self.add(self.cashier, 2, "09:00", "13:00")
        self.add(self.cashier, 2, "12:00", "15:00", expect=409)
        self.add(self.cashier, 2, "13:00", "17:00")
        self.add(self.pharm, 2, "12:00", "15:00")

    def test_overnight_slot_overlaps_next_day_and_wraps_the_week(self):
        self.add(self.cashier, 0, "22:00", "06:00")
        self.add(self.cashier, 1, "05:00", "08:00", expect=409)
        self.add(self.cashier, 1, "06:00", "08:00")
        self.add(self.cashier, 6, "23:00", "07:00")
        self.add(self.cashier, 0, "01:00", "02:00", expect=409)

    def test_update_ignores_itself_and_delete_works(self):
        a = self.add(self.cashier, 3, "09:00", "13:00")
        r = self.c.put(f"/api/rota/{a['id']}", json={"end_time": "14:00"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["end_time"], "14:00")
        b = self.add(self.cashier, 3, "15:00", "18:00")
        self.assertEqual(self.c.put(f"/api/rota/{b['id']}", json={"start_time": "13:30"}, headers=self.h["admin"]).status_code, 409)
        self.assertEqual(self.c.put(f"/api/rota/{b['id']}", json={"start_time": "14:00"}, headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.delete(f"/api/rota/{b['id']}", headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.delete(f"/api/rota/{b['id']}", headers=self.h["admin"]).status_code, 200)
        self.assertEqual(self.c.delete(f"/api/rota/{b['id']}", headers=self.h["admin"]).status_code, 404)

    def test_validation(self):
        base = {"user_id": self.cashier, "weekday": 1, "start_time": "09:00", "end_time": "17:00"}
        for bad in ({"weekday": 7}, {"weekday": -1}, {"start_time": "9:00"}, {"end_time": "24:00"}, {"end_time": "09:00"}, {"user_id": 99999}):
            body = {**base, **bad}
            r = self.c.post("/api/rota", json=body, headers=self.h["admin"])
            self.assertIn(r.status_code, (404, 422), bad)

    def test_day_off_and_leave_warnings(self):
        db = SessionLocal()
        u = db.query(User).filter(User.id == self.cashier).first()
        u.weekly_off = "Friday"
        monday = clock.today() - timedelta(days=clock.today().weekday())
        db.add(Leave(user_id=self.cashier, branch_id=u.branch_id or 1, date_from=monday + timedelta(days=2), date_to=monday + timedelta(days=2), kind="vacation"))
        db.commit()
        db.close()
        self.add(self.cashier, 4, "09:00", "17:00")   # Friday = day off
        self.add(self.cashier, 2, "09:00", "17:00")   # Wednesday = leave
        self.add(self.cashier, 1, "09:00", "17:00")   # clean
        rows = {e["weekday"]: e for e in self.c.get("/api/rota", headers=self.h["admin"]).json()["entries"]}
        self.assertEqual([w["code"] for w in rows[4]["warnings"]], ["day_off"])
        self.assertEqual([w["code"] for w in rows[2]["warnings"]], ["on_leave"])
        self.assertEqual(rows[1]["warnings"], [])
        self.assertTrue(rows[4]["warnings"][0]["message_ar"])

    def test_week_hours_warning(self):
        for d in range(6):
            self.add(self.pharm, d, "08:00", "20:00")   # 72 h
        rows = self.c.get("/api/rota/mine", headers=self.h["admin"]).json()["entries"]
        self.assertEqual(rows, [])  # admin has no slots of their own
        rows = self.c.get(f"/api/rota?user_id={self.pharm}", headers=self.h["admin"]).json()["entries"]
        self.assertTrue(all(any(w["code"] == "week_hours" for w in e["warnings"]) for e in rows))
        w = next(w for e in rows for w in e["warnings"] if w["code"] == "week_hours")
        self.assertIn("٧٢", w["message_ar"])  # the Arabic message carries Arabic-Indic digits
        self.assertIn("72", w["message_en"])  # the English one stays Latin

    def test_copy_employee_and_day(self):
        self.add(self.cashier, 5, "09:00", "17:00")
        self.add(self.cashier, 6, "09:00", "17:00")
        r = self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "to_user_id": self.pharm}, headers=self.h["admin"])
        self.assertEqual(r.json(), {"copied": 2})
        again = self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "to_user_id": self.pharm}, headers=self.h["admin"])
        self.assertEqual(again.status_code, 409)
        ok = self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "to_user_id": self.pharm, "replace": True}, headers=self.h["admin"])
        self.assertEqual(ok.json(), {"copied": 2})
        rows = self.c.get(f"/api/rota?user_id={self.pharm}", headers=self.h["admin"]).json()["entries"]
        self.assertEqual(len(rows), 2)
        d = self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "from_weekday": 5, "to_weekdays": [0, 1, 2]}, headers=self.h["admin"])
        self.assertEqual(d.json(), {"copied": 3})
        mine = self.c.get(f"/api/rota?user_id={self.cashier}", headers=self.h["admin"]).json()["entries"]
        self.assertEqual(sorted(e["weekday"] for e in mine), [0, 1, 2, 5, 6])
        self.assertEqual(self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "to_user_id": self.pharm}, headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "to_user_id": self.cashier}, headers=self.h["admin"]).status_code, 422)
        self.assertEqual(self.c.post("/api/rota/copy", json={"from_user_id": self.cashier, "from_weekday": 3, "to_weekdays": [4]}, headers=self.h["admin"]).status_code, 422)

    def test_sync_weekly_off_both_ways(self):
        for d in (5, 6, 0, 1, 2):
            self.add(self.cashier, d, "09:00", "17:00")
        self.add(self.cashier, 4, "10:00", "14:00")  # Friday, the weekly off
        db = SessionLocal()
        db.query(User).filter(User.id == self.cashier).first().weekly_off = "Friday"
        db.commit()
        db.close()
        r = self.c.post("/api/rota/sync-weekly-off", json={"user_id": self.cashier, "direction": "off_to_rota"}, headers=self.h["admin"])
        self.assertEqual(r.json()["removed"], 1)
        r = self.c.post("/api/rota/sync-weekly-off", json={"user_id": self.cashier, "direction": "rota_to_off"}, headers=self.h["admin"])
        self.assertEqual(r.json()["weekly_off"], "Thursday,Friday")
        db = SessionLocal()
        self.assertEqual(db.query(User).filter(User.id == self.cashier).first().weekly_off, "Thursday,Friday")
        db.close()
        # no slots at all: refuse to invent a day off
        self.assertEqual(self.c.post("/api/rota/sync-weekly-off", json={"user_id": self.pharm, "direction": "rota_to_off"}, headers=self.h["admin"]).status_code, 422)
        self.assertEqual(self.c.post("/api/rota/sync-weekly-off", json={"user_id": self.cashier, "direction": "off_to_rota"}, headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.post("/api/rota/sync-weekly-off", json={"user_id": self.cashier, "direction": "x"}, headers=self.h["admin"]).status_code, 422)

    def test_compare_scheduled_vs_actual(self):
        # March 2026: Mondays are 2, 9, 16, 23, 30 (5 days). Cashier works Mon 09:00-17:00 (8 h each).
        self.add(self.cashier, 0, "09:00", "17:00")
        db = SessionLocal()
        db.query(RotaEntry).update({"created_at": datetime(2026, 1, 1)})
        db.query(Attendance).delete()
        u = db.query(User).filter(User.id == self.cashier).first()
        br = u.branch_id or 1
        # Mar 2: on time, full day. Mar 9: 30 min late, leaves 45 min early. Mar 16: on leave. Mar 23: absent. Mar 30: on time, 9 h (1 h extra).
        for day, cin, cout in ((2, (9, 0), (17, 0)), (9, (9, 30), (16, 15)), (30, (9, 0), (18, 0))):
            db.add(Attendance(user_id=self.cashier, branch_id=br, work_date=date(2026, 3, day),
                              check_in=datetime(2026, 3, day, *cin), check_out=datetime(2026, 3, day, *cout)))
        db.add(Leave(user_id=self.cashier, branch_id=br, date_from=date(2026, 3, 16), date_to=date(2026, 3, 16), kind="vacation"))
        db.commit()
        db.close()
        r = self.c.get("/api/rota/compare?month=2026-03", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        row = [e for e in r.json()["employees"] if e["user_id"] == self.cashier][0]
        self.assertEqual(row["scheduled_hours"], 32.0)     # 4 Mondays, the leave day is not scheduled
        self.assertEqual(row["scheduled_so_far"], 32.0)
        self.assertEqual(row["actual_hours"], 8 + 6.75 + 9)
        self.assertEqual(row["difference"], round(23.75 - 32, 2))
        self.assertEqual([x["minutes"] for x in row["late_days"]], [30])
        self.assertEqual([x["minutes"] for x in row["early_days"]], [45])
        self.assertEqual(row["absent_days"], ["2026-03-23"])
        self.assertEqual(self.c.get("/api/rota/compare", headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.get("/api/rota/compare?month=2026-13", headers=self.h["admin"]).status_code, 400)
        self.assertEqual(self.c.get("/api/rota/compare?month=bad", headers=self.h["admin"]).status_code, 422)

    def test_attendance_report_and_export_carry_rota_columns_for_owner_only(self):
        self.add(self.cashier, 0, "09:00", "17:00")
        db = SessionLocal()
        db.query(RotaEntry).update({"created_at": datetime(2026, 1, 1)})
        db.query(Attendance).delete()
        u = db.query(User).filter(User.id == self.cashier).first()
        db.add(Attendance(user_id=self.cashier, branch_id=u.branch_id or 1, work_date=date(2026, 3, 2),
                          check_in=datetime(2026, 3, 2, 9, 0), check_out=datetime(2026, 3, 2, 17, 0)))
        db.commit()
        db.close()
        rep = self.c.get("/api/attendance/report?month=2026-03", headers=self.h["admin"]).json()["employees"]
        row = [e for e in rep if e["user_id"] == self.cashier][0]
        self.assertEqual(row["rota_scheduled_hours"], 40.0)   # 5 Mondays in March 2026
        self.assertEqual(row["rota_difference"], -32.0)
        self.assertEqual(row["rota_absent_count"], 4)
        other = [e for e in rep if e["user_id"] != self.cashier][0]
        self.assertIsNone(other["rota_difference"])
        shift_rep = self.c.get("/api/attendance/report?month=2026-03", headers=self.h["shift"]).json()["employees"]
        self.assertTrue(all("rota_difference" not in e for e in shift_rep))
        for fmt in ("xlsx", "pdf"):
            r = self.c.get(f"/api/reports/export?report_type=attendance&fmt={fmt}&month=2026-03", headers=self.h["admin"])
            self.assertEqual(r.status_code, 200, r.text)
        x = self.c.get("/api/reports/export?report_type=attendance&fmt=xlsx&month=2026-03", headers=self.h["admin"]).content
        self.assertIn(b"Rota Diff", _xlsx_text(x))
        x = self.c.get("/api/reports/export?report_type=attendance&fmt=xlsx&month=2026-03", headers=self.h["shift"]).content
        self.assertNotIn(b"Rota Diff", _xlsx_text(x))

    def test_audit_log(self):
        a = self.add(self.cashier, 5, "10:00", "12:00")
        self.c.put(f"/api/rota/{a['id']}", json={"note": "x"}, headers=self.h["admin"])
        self.c.delete(f"/api/rota/{a['id']}", headers=self.h["admin"])
        db = SessionLocal()
        acts = {r.action for r in db.query(AuditLog).filter(AuditLog.entity_type == "rota_entry").all()}
        db.close()
        self.assertTrue({"ROTA_CREATED", "ROTA_UPDATED", "ROTA_DELETED"} <= acts)


if __name__ == "__main__":
    unittest.main()
