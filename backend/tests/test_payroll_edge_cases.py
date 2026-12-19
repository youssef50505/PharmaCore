"""Payroll edge cases worked by hand (March 2026, 4160.00 salary = 20.00 an hour, insurance 11%, tax 10% above 1000.00):
someone who joins or leaves mid-month, a net below zero, tiny amounts and their rounding, and hours worked on the weekly
day off. Every figure is hand-computed. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_edges_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pe.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, PayrollPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402
from support import dec  # noqa: E402

MONTH = "2026-03"
ABSENT = date(2026, 3, 17)     # a Tuesday
RATES = {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": "12", "payroll_insurance_floor": "0",
         "payroll_insurance_ceiling": "0", "payroll_tax_exempt_monthly": "0",
         "payroll_tax_brackets": '[{"up_to":1000,"pct":0},{"up_to":null,"pct":10}]'}


def scheduled(start=date(2026, 3, 1), end=date(2026, 3, 31)):
    d, out = start, []
    while d <= end:
        if d.weekday() != 4:
            out.append(d)
        d += timedelta(days=1)
    return out



class PayrollEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            cls.ids = {}
            plan = {"joiner_rows": "cashier", "joiner_none": "pharmacist", "leaver": "shift", "negative": "assistant",
                    "tiny": "delivery", "dayoff": "inventory"}
            for key, username in plan.items():
                u = db.query(User).filter(User.username == username).first()
                u.salary, u.shift_schedule, u.weekly_off = 4160.0, "09:00-17:00", "friday"
                u.created_at = datetime(2026, 3, 1)
                u.allowance = 0.0
                cls.ids[key] = u.id
                cls._u = u

                def attend(days, hours=8):
                    for d in days:
                        start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                        db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start,
                                          check_out=start + timedelta(hours=hours), shift_name="x", status="present", source="manual"))
                if key == "joiner_rows":
                    u.hire_date, u.created_at = date(2026, 3, 16), datetime(2026, 3, 16)
                    attend(scheduled(date(2026, 3, 16)))
                elif key == "joiner_none":
                    u.hire_date, u.created_at = date(2026, 3, 16), datetime(2026, 3, 16)
                elif key == "leaver":
                    u.termination_date, u.is_active = date(2026, 3, 10), False
                elif key == "negative":
                    attend(scheduled())
                elif key == "tiny":
                    u.salary = 100.0
                    attend([date(2026, 3, 2)])
                elif key == "dayoff":
                    u.overtime_limit_hours, u.overtime_multiplier = 200.0, 2.0
                    attend(scheduled() + [date(2026, 3, 6), date(2026, 3, 13), date(2026, 3, 20)])
            # a month's salary is paid even with no attendance rows, so nobody outside this plan keeps a salary in the
            # fixture: otherwise the demo owner's own salary lands in the month under test
            db.query(User).filter(~User.id.in_(list(cls.ids.values()))).update({User.salary: 0.0}, synchronize_session=False)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        r = cls.c.put("/api/settings", json={"settings": RATES}, headers=cls.h)
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def row(self, who):
        r = self.c.get(f"/api/attendance/report?month={MONTH}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return [e for e in r.json()["employees"] if e["user_id"] == self.ids[who]][0]

    def pin(self, e, **want):
        for k, v in want.items():
            self.assertEqual(e[k], v, f"{k}: got {e[k]}, hand-computed {v}")

    def test_a_someone_who_joined_on_the_16th_is_paid_for_the_hours_he_worked_and_is_not_absent_before_that(self):
        # 16th to 31st is 16 days, less the Fridays on the 20th and 27th: 14 days x 8 h = 112 h
        self.pin(self.row("joiner_rows"), hours=112.0, absent_count=0, total_pay=2240.0,   # 112 x 20.00
                 insurance_employee=246.40,        # 11% of 2240.00
                 income_tax=99.36,                 # (2240.00 - 246.40 - 1000) x 10%
                 net_pay=1894.24)                  # 2240.00 - 246.40 - 99.36

    def test_b_a_joiner_with_no_rows_yet_gets_the_days_since_he_started_of_the_months_scheduled_days(self):
        # 14 of the month's 27 scheduled days: 4160 x 14 / 27 = 2157.0370 -> 2157.04
        self.pin(self.row("joiner_none"), pro_rata=True, pro_rata_days=14, pro_rata_scheduled_days=27,
                 pro_rata_amount=2157.04, total_pay=2157.04,
                 insurance_employee=237.27,        # 11% of 2157.04 = 237.2744
                 income_tax=91.98,                 # (2157.04 - 237.27 - 1000) x 10% = 91.977
                 net_pay=1827.79)                  # 2157.04 - 237.27 - 91.98

    def test_c_a_leaver_with_no_rows_is_paid_up_to_his_last_day_and_not_marked_absent_after_it(self):
        # 1st to 10th is 10 days less the Friday the 6th: 9 of 27. 4160 x 9 / 27 = 1386.6667 -> 1386.67
        self.pin(self.row("leaver"), pro_rata=True, pro_rata_days=9, absent_count=0, total_pay=1386.67,
                 insurance_employee=152.53,        # 11% of 1386.67 = 152.5337
                 income_tax=23.41,                 # (1386.67 - 152.53 - 1000) x 10% = 23.414
                 net_pay=1210.73)

    def test_d_a_net_below_zero_is_shown_as_it_is_and_nobody_is_paid_it(self):
        r = self.c.post("/api/advances", headers=self.h, json={"user_id": self.ids["negative"], "amount": 5000.0, "advance_date": "2026-03-05", "installments": 1})
        self.assertEqual(r.status_code, 200, r.text)
        e = self.row("negative")
        # 216 h = 4320.00; insurance 475.20; tax (4320.00 - 475.20 - 1000) x 10% = 284.48; 4320.00 - 5000.00 - 475.20 - 284.48 = -1439.68
        self.pin(e, total_pay=4320.0, advance_deduction=5000.0, insurance_employee=475.20, income_tax=284.48, net_pay=-1439.68)
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h, json={"month": MONTH, "note": ""}).status_code, 200)
        run = self.c.post("/api/payroll/run", headers=self.h, json={"month": MONTH, "payment_method": "bank_transfer"})
        self.assertEqual(run.status_code, 200, run.text)
        db = SessionLocal()
        try:
            paid = {p.user_id: p.amount for p in db.query(PayrollPayment).filter(PayrollPayment.month == MONTH).all()}
        finally:
            db.close()
        self.assertNotIn(self.ids["negative"], paid)
        row = [x for x in run.json()["employees"] if x["user_id"] == self.ids["negative"]][0]
        self.assertEqual((row["net_pay"], row["paid"]), (-1439.68, False))
        self.assertEqual(run.json()["paid_now"], 5)  # the other five are paid, only the negative one waits
        self.assertEqual(dec(paid[self.ids["joiner_rows"]]), dec(1894.24))
        self.assertEqual(dec(paid[self.ids["dayoff"]]), dec(4585.60))

    def test_e_a_tiny_salary_rounds_each_line_to_the_piaster_and_pays_no_tax_under_the_threshold(self):
        # 100.00 / 208 x 8 h = 3.8462 -> 3.85; 11% of 3.85 = 0.4235 -> 0.42
        self.pin(self.row("tiny"), hourly_rate=0.48, regular_pay=3.85, total_pay=3.85, insurance_employee=0.42, income_tax=0.0, net_pay=3.43)

    def test_f_hours_on_the_weekly_day_off_count_like_any_other_hours_and_past_the_limit_are_overtime(self):
        # 27 scheduled days x 8 h + 3 Fridays x 8 h = 240 h; his limit is 200 h, 40 h at 2.0 x 20.00
        self.pin(self.row("dayoff"), hours=240.0, overtime_paid_hours=40.0, absent_count=0,
                 regular_pay=4000.0, overtime_pay=1600.0, total_pay=5600.0,
                 insurance_employee=616.0,         # 11% of 5600.00
                 income_tax=398.40,                # (5600.00 - 616.00 - 1000) x 10%
                 net_pay=4585.60)

    def test_g_a_net_below_zero_says_it_is_not_paid_and_next_month_starts_from_zero(self):
        from app.modules.hr.payslip import build_payslips_pdf, unpaid_note
        e = self.row("negative")
        self.assertEqual(e["net_pay"], -1439.68)
        self.assertIn("not paid", unpaid_note(e, False))
        self.assertIn("settles it by hand", unpaid_note(e, False))
        self.assertIn("لن يُصرف", unpaid_note(e, True))
        self.assertEqual(unpaid_note(self.row("dayoff"), False), "")          # a positive net carries no such line
        longer = len(build_payslips_pdf([e], MONTH, {}, "en"))
        self.assertGreater(longer, 1000)                                      # the page is built with the note
        # April: one 8 h day, 160.00. Nothing from March's -1439.68 comes with it.
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.id == self.ids["negative"]).one()
            start = datetime(2026, 4, 6, 9, 0)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=date(2026, 4, 6), check_in=start,
                              check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/attendance/report?month=2026-04", headers=self.h)
        a = [x for x in r.json()["employees"] if x["user_id"] == self.ids["negative"]][0]
        self.pin(a, hours=8.0, total_pay=160.0, advance_deduction=0.0, bonus_amount=0.0,
                 insurance_employee=17.60,         # 11% of 160.00
                 income_tax=0.0, net_pay=142.40)   # 160.00 - 17.60
        db = SessionLocal()
        try:
            self.assertEqual(db.query(PayrollPayment).filter(PayrollPayment.month == "2026-04").count(), 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
