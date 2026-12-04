"""Employee advances and loans: owner-only, installments, outstanding balance, skip a month, cancel, audit."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_adv_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'adv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, PayrollMonthLock, PayrollSnapshot, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class AdvanceTests(unittest.TestCase):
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

    def make(self, user, amount=1000, installments=3, day="2026-03-10", note="سلفة"):
        r = self.c.post("/api/advances", json={"user_id": user, "amount": amount, "advance_date": day,
                                               "installments": installments, "note": note}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_advance_into_a_locked_payroll_month_is_refused(self):
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month="2025-05", locked_by=self.pharm, note="t"))
            db.commit()
        finally:
            db.close()
        for day, n in (("2025-05-10", 1), ("2025-04-20", 3)):  # first installment, or a later one, lands in the locked month
            r = self.c.post("/api/advances", json={"user_id": self.cashier, "amount": 300, "advance_date": day,
                                                   "installments": n, "note": "locked"}, headers=self.h["admin"])
            self.assertEqual(r.status_code, 409, r.text)
            self.assertEqual(r.json()["code"], "payroll_month_locked")
        r = self.c.post("/api/advances", json={"user_id": self.cashier, "amount": 300, "advance_date": "2025-06-10",
                                               "installments": 2, "note": "after"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)

    def test_owner_only(self):
        body = {"user_id": self.cashier, "amount": 100, "advance_date": "2026-03-10", "installments": 1}
        for who in ("cashier", "shift"):
            self.assertEqual(self.c.post("/api/advances", json=body, headers=self.h[who]).status_code, 403)
            self.assertEqual(self.c.get("/api/advances", headers=self.h[who]).status_code, 403)
            self.assertEqual(self.c.get("/api/advances/balances", headers=self.h[who]).status_code, 403)
        self.assertEqual(self.c.get("/api/advances").status_code, 401)

    def test_create_splits_installments_with_remainder_on_last(self):
        a = self.make(self.cashier, 1000, 3, "2026-03-10")
        self.assertEqual([i["period"] for i in a["schedule"]], ["2026-03", "2026-04", "2026-05"])
        self.assertEqual([i["amount"] for i in a["schedule"]], [333.33, 333.33, 333.34])
        self.assertEqual(round(sum(i["amount"] for i in a["schedule"]), 2), 1000.0)
        self.assertEqual(a["outstanding"], 1000.0)
        self.assertEqual(a["status"], "active")

    def test_validation(self):
        for bad in ({"amount": 0}, {"amount": -5}, {"installments": 0}, {"installments": 61}, {"user_id": 99999}, {"advance_date": "nope"}):
            body = {"user_id": self.cashier, "amount": 100, "advance_date": "2026-03-10", "installments": 2}
            body.update(bad)
            self.assertIn(self.c.post("/api/advances", json=body, headers=self.h["admin"]).status_code, (400, 404, 422), bad)

    def test_tiny_amount_and_too_many_installments_rejected_in_arabic(self):
        body = {"user_id": self.cashier, "advance_date": "2026-03-10"}
        h = dict(self.h["admin"], **{"X-UI-Lang": "ar"})
        r = self.c.post("/api/advances", json=dict(body, amount=0.004, installments=1), headers=h)
        self.assertEqual(r.status_code, 422)
        self.assertIn("صغير", r.json()["detail"])
        r = self.c.post("/api/advances", json=dict(body, amount=0.02, installments=3), headers=h)
        self.assertEqual(r.status_code, 422)
        self.assertIn("الأقساط", r.json()["detail"])
        r = self.c.post("/api/advances", json=dict(body, amount=1, installments=60), headers=h)
        self.assertEqual(r.status_code, 422)  # 59 x 0.02 would exceed 1.00 and leave a negative last installment
        r = self.c.post("/api/advances", json=dict(body, amount=0.02, installments=2), headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual([i["amount"] for i in r.json()["schedule"]], [0.01, 0.01])
        r = self.c.post("/api/advances", json=dict(body, amount=0.02, installments=3), headers=self.h["admin"])
        self.assertEqual(r.status_code, 422)
        self.assertIn("Too many", r.json()["detail"])

    def test_skip_and_cancel_errors_in_arabic(self):
        h = dict(self.h["admin"], **{"X-UI-Lang": "ar"})
        a = self.make(self.pharm, amount=300, installments=3, day="2026-04-10", note="x1")
        r = self.c.post(f"/api/advances/{a['id']}/skip", json={"period": "2030-01"}, headers=h)
        self.assertEqual(r.status_code, 404)
        self.assertNotRegex(r.json()["detail"], "[A-Za-z]{4}")
        self.c.post(f"/api/advances/{a['id']}/cancel", json={}, headers=h)
        r = self.c.post(f"/api/advances/{a['id']}/cancel", json={}, headers=h)
        self.assertEqual(r.status_code, 409)
        self.assertNotRegex(r.json()["detail"], "[A-Za-z]{4}")

    def test_balances_per_employee_and_list_filter(self):
        a = self.make(self.pharm, 600, 2, "2026-04-01")
        bal = self.c.get("/api/advances/balances", headers=self.h["admin"]).json()
        row = [b for b in bal["employees"] if b["user_id"] == self.pharm][0]
        self.assertEqual(row["outstanding"], 600.0)
        lst = self.c.get(f"/api/advances?user_id={self.pharm}", headers=self.h["admin"]).json()
        self.assertTrue(all(x["user_id"] == self.pharm for x in lst["advances"]))
        self.assertIn(a["id"], [x["id"] for x in lst["advances"]])

    def test_skip_month_pushes_installment_to_the_end(self):
        a = self.make(self.cashier, 300, 3, "2026-06-05")
        r = self.c.post(f"/api/advances/{a['id']}/skip", json={"period": "2026-07", "reason": "ظروف"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        sched = r.json()["schedule"]
        live = [(i["period"], i["status"]) for i in sched]
        self.assertIn(("2026-07", "skipped"), live)
        self.assertEqual([i["period"] for i in sched if i["status"] == "due"], ["2026-06", "2026-08", "2026-09"])
        self.assertEqual(r.json()["outstanding"], 300.0)
        again = self.c.post(f"/api/advances/{a['id']}/skip", json={"period": "2026-07"}, headers=self.h["admin"])
        self.assertEqual(again.status_code, 409)
        db = SessionLocal()
        try:
            self.assertIsNotNone(db.query(AuditLog).filter(AuditLog.action == "ADVANCE_INSTALLMENT_SKIPPED").first())
        finally:
            db.close()
        missing = self.c.post(f"/api/advances/{a['id']}/skip", json={"period": "2030-01"}, headers=self.h["admin"])
        self.assertEqual(missing.status_code, 404)

    def test_cancel_removes_outstanding_and_is_audited(self):
        a = self.make(self.cashier, 200, 2, "2026-08-01")
        r = self.c.post(f"/api/advances/{a['id']}/cancel", json={"reason": "خطأ في الإدخال"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["status"], "cancelled")
        self.assertEqual(r.json()["outstanding"], 0.0)
        self.assertEqual(self.c.post(f"/api/advances/{a['id']}/cancel", json={}, headers=self.h["admin"]).status_code, 409)
        db = SessionLocal()
        try:
            actions = {x.action for x in db.query(AuditLog).all()}
        finally:
            db.close()
        self.assertTrue({"ADVANCE_CREATED", "ADVANCE_CANCELLED"} <= actions)

    def test_payroll_report_shows_deduction_line_for_owner_only(self):
        self.make(self.cashier, 400, 2, "2026-09-03")
        r = self.c.get("/api/attendance/report?month=2026-09", headers=self.h["admin"]).json()
        row = [e for e in r["employees"] if e["user_id"] == self.cashier][0]
        self.assertEqual(row["advance_deduction"], 200.0)
        bal = {b["user_id"]: b["outstanding"] for b in self.c.get("/api/advances/balances", headers=self.h["admin"]).json()["employees"]}
        self.assertEqual(row["advance_outstanding"], bal[self.cashier])
        self.assertEqual(row["pay_after_advances"], round(row["total_pay"] - 200.0, 2))
        self.assertEqual(row["advance_lines"][0]["period"], "2026-09")
        nxt = self.c.get("/api/attendance/report?month=2026-10", headers=self.h["admin"]).json()
        self.assertEqual([e for e in nxt["employees"] if e["user_id"] == self.cashier][0]["advance_deduction"], 200.0)
        sm = self.c.get("/api/attendance/report?month=2026-09", headers=self.h["shift"]).json()
        for e in sm["employees"]:
            self.assertNotIn("advance_deduction", e)
            self.assertNotIn("advance_outstanding", e)

    def test_skipped_month_has_no_deduction_and_settle_marks_paid(self):
        a = self.make(self.pharm, 300, 3, "2026-01-02")
        self.c.post(f"/api/advances/{a['id']}/skip", json={"period": "2026-02"}, headers=self.h["admin"])
        rep = lambda m, h="admin": [e for e in self.c.get(f"/api/attendance/report?month={m}", headers=self.h[h]).json()["employees"] if e["user_id"] == self.pharm][0]
        self.assertEqual(rep("2026-01")["advance_deduction"], 100.0)
        self.assertEqual(rep("2026-02")["advance_deduction"], 0.0)
        self.assertEqual(self.c.post("/api/advances/settle", json={"period": "2026-01"}, headers=self.h["shift"]).status_code, 403)
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month="2026-01", locked_by=self.pharm, note="t"))
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/advances/settle", json={"period": "2026-01"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["settled_installments"], 1)
        self.assertEqual(r.json()["total"], 100.0)
        self.assertEqual(rep("2026-01")["advance_deduction"], 100.0)  # paid still shows on that month's sheet
        lst = self.c.get(f"/api/advances?user_id={self.pharm}", headers=self.h["admin"]).json()["advances"]
        mine = [x for x in lst if x["id"] == a["id"]][0]
        self.assertEqual(mine["outstanding"], 200.0)
        self.assertEqual(self.c.post("/api/advances/settle", json={"period": "2026-01"}, headers=self.h["admin"]).json()["settled_installments"], 0)

    def test_settle_an_open_month_is_refused_until_payroll_is_final(self):
        # Settling a month that was never locked marked its installments paid although payroll withheld nothing,
        # so the advance looked repaid while the employee still held the money.
        a = self.make(self.cashier, 120, 1, "2025-08-05")
        r = self.c.post("/api/advances/settle", json={"period": "2025-08"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "advance_settle_month_not_locked")
        mine = [x for x in self.c.get("/api/advances", headers=self.h["admin"]).json()["advances"] if x["id"] == a["id"]][0]
        self.assertEqual((mine["status"], mine["outstanding"]), ("active", 120.0))
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month="2025-08", locked_by=self.pharm, note="t"))
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/advances/settle", json={"period": "2025-08"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["settled_installments"], r.json()["total"]), (1, 120.0))

    def test_settle_a_locked_month_without_a_snapshot_still_marks_everything_paid(self):
        a = self.make(self.cashier, 120, 1, "2025-09-05")
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month="2025-09", locked_by=self.pharm, note="t"))  # locked before snapshots existed
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/advances/settle", json={"period": "2025-09"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["settled_installments"], r.json()["total"]), (1, 120.0))
        self.assertEqual((r.json()["carried_installments"], r.json()["carried_total"]), (0, 0.0))
        mine = [x for x in self.c.get("/api/advances", headers=self.h["admin"]).json()["advances"] if x["id"] == a["id"]][0]
        self.assertEqual(mine["status"], "settled")
        self.assertEqual(mine["outstanding"], 0.0)

    def test_settle_locked_month_recovers_only_up_to_pay(self):
        # locked sheet: cashier has 500 pay + 50 bonus against an 800 installment; pharmacist has 0 against 300.
        big = self.make(self.cashier, 800, 1, "2026-11-03")
        zero = self.make(self.pharm, 300, 1, "2026-11-04")
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month="2026-11", locked_by=self.pharm, note="t"))
            db.add(PayrollSnapshot(month="2026-11", user_id=self.cashier, version=1,
                                   data=json.dumps({"user_id": self.cashier, "total_pay": 500, "bonus_amount": 50, "advance_deduction": 800})))
            db.add(PayrollSnapshot(month="2026-11", user_id=self.pharm, version=1,
                                   data=json.dumps({"user_id": self.pharm, "total_pay": 0, "bonus_amount": 0, "advance_deduction": 300})))
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/advances/settle", json={"period": "2026-11"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["settled_installments"], r.json()["total"]), (1, 550.0))
        self.assertEqual((r.json()["carried_installments"], r.json()["carried_total"]), (2, 550.0))
        got = {x["id"]: x for x in self.c.get("/api/advances", headers=self.h["admin"]).json()["advances"]}
        mine = got[big["id"]]
        self.assertEqual(mine["status"], "active")  # 250 is still owed
        self.assertEqual(mine["outstanding"], 250.0)
        self.assertEqual([(i["period"], i["amount"], i["status"]) for i in mine["schedule"]],
                         [("2026-11", 550.0, "paid"), ("2026-12", 250.0, "due")])  # split, rest carried to the end
        his = got[zero["id"]]
        self.assertEqual(his["outstanding"], 300.0)
        self.assertEqual([(i["period"], i["amount"], i["status"]) for i in his["schedule"]],
                         [("2026-11", 300.0, "skipped"), ("2026-12", 300.0, "due")])  # nothing to withhold from: whole month carried
        self.assertTrue(his["schedule"][0]["skip_reason"])
        db = SessionLocal()
        try:
            log = db.query(AuditLog).filter(AuditLog.action == "ADVANCE_MONTH_SETTLED").order_by(AuditLog.id.desc()).first()
            self.assertIn("split", log.details)
            self.assertIn("800.0", log.details)  # the original amount survives in the audit log
        finally:
            db.close()
        again = self.c.post("/api/advances/settle", json={"period": "2026-11"}, headers=self.h["admin"])
        self.assertEqual((again.json()["settled_installments"], again.json()["carried_installments"]), (0, 0))  # idempotent

    def test_settling_a_future_month_is_refused(self):
        a = self.make(self.pharm, 300, 3, "2026-01-02")
        r = self.c.post("/api/advances/settle", json={"period": "2099-01"}, headers=self.h["admin"])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "advance_settle_future_month")
        mine = [x for x in self.c.get(f"/api/advances?user_id={self.pharm}", headers=self.h["admin"]).json()["advances"] if x["id"] == a["id"]][0]
        self.assertEqual(mine["outstanding"], 300.0)

    def test_advance_fully_repaid_becomes_settled(self):
        a = self.make(self.cashier, 50, 1, "2025-12-01")
        db = SessionLocal()
        try:
            db.add(PayrollMonthLock(month="2025-12", locked_by=self.pharm, note="t"))
            db.commit()
        finally:
            db.close()
        self.c.post("/api/advances/settle", json={"period": "2025-12"}, headers=self.h["admin"])
        got = [x for x in self.c.get("/api/advances?status=settled", headers=self.h["admin"]).json()["advances"] if x["id"] == a["id"]]
        self.assertEqual(len(got), 1)


if __name__ == "__main__":
    unittest.main()
