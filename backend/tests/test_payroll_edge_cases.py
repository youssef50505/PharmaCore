"""Payroll calculation edge cases: month boundaries, zero hours, bonus, advance larger than pay.

Tests only: this file does not change any production code or stored payroll data. It pins down what
`build_report` / `month_deductions` do at the edges the owner asked about, and it documents two
behaviour quirks found while writing it (see the class docstring of the related tests):

* `total_pay` is computed from unrounded components, so it can be 0.01 away from
  `regular_pay + overtime_pay` (both rounded). The payslip prints the rounded lines and the
  unrounded total, so its lines can be a cent off its own net pay. `test_19` marks this.
* `overtime_limit_hours = 0` behaves exactly like "no limit set" (no overtime is ever paid),
  because the code tests `if limit` instead of `if limit is not None`. `test_18` pins it.

Run: python -m pytest tests/test_payroll_edge_cases.py -q
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, time, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_edge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'payroll_edge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AdvanceInstallment, Attendance, EmployeeAdvance, PayrollBonus, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core import clock

# One dedicated employee per concern so the tests never lean on each other's attendance rows.
EMPLOYEES = {
    "boundary": ("Edge Boundary", "Morning (09:00 - 17:00)"),
    "night": ("Edge Night", "Evening (16:00 - 00:00)"),
    "zero": ("Edge Zero", "Morning (09:00 - 17:00)"),
    "bonus": ("Edge Bonus", "Morning (09:00 - 17:00)"),
    "advance": ("Edge Advance", "Morning (09:00 - 17:00)"),
    "ot": ("Edge Overtime", "Morning (09:00 - 17:00)"),
}


class PayrollEdgeCaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # Clean slate: only the rows this file creates take part in the numbers.
            db.query(Attendance).delete()
            db.query(PayrollBonus).delete()
            db.query(AdvanceInstallment).delete()
            db.query(EmployeeAdvance).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            branch_id = admin.branch_id
            cls.uid = {}
            for key, (name_en, schedule) in EMPLOYEES.items():
                u = User(
                    username=f"edge_{key}",
                    full_name_en=name_en,
                    full_name_ar=name_en,
                    password_hash=hash_password("edge12345"),
                    role="assistant",
                    branch_id=branch_id,
                    salary=5200.0,          # 5200 / 208 = 25.00 per hour
                    shift_schedule=schedule,
                    weekly_off="Friday",
                    overtime_limit_hours=20.0,
                    overtime_multiplier=1.5,
                    is_active=True,
                    created_at=datetime(2025, 1, 1),
                )
                db.add(u)
                db.flush()
                cls.uid[key] = u.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # ------------------------------------------------------------------ helpers

    def _report(self, month):
        r = self.c.get(f"/api/attendance/report?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return {e["user_id"]: e for e in r.json()["employees"]}

    def _row(self, key, month):
        return self._report(month)[self.uid[key]]

    def _set_user(self, key, **fields):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.id == self.uid[key]).first()
            for k, v in fields.items():
                setattr(u, k, v)
            db.commit()
        finally:
            db.close()

    def _att_range(self, key, work_date, check_in, check_out):
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.id == self.uid[key]).first()
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=work_date,
                              check_in=check_in, check_out=check_out, source="manual"))
            db.commit()
        finally:
            db.close()

    def _att(self, key, work_date, start_hour, hours):
        start = datetime.combine(work_date, time(start_hour, 0))
        self._att_range(key, work_date, start, start + timedelta(hours=hours))

    def _advance(self, key, amount, advance_date, installments=1, note="سلفة"):
        r = self.c.post("/api/advances", json={"user_id": self.uid[key], "amount": amount,
                                               "advance_date": advance_date, "installments": installments,
                                               "note": note}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _bonus(self, key, month, amount, note="مكافأة"):
        r = self.c.put("/api/payroll/bonus", json={"user_id": self.uid[key], "month": month,
                                                   "amount": amount, "note": note}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    # ------------------------------------------------------- month boundaries

    def test_01_month_boundary_counts_only_days_inside_the_month(self):
        self._set_user("boundary", salary=5200.0, overtime_limit_hours=20.0, overtime_multiplier=1.5)
        self._att("boundary", date(2026, 3, 31), 9, 8)   # previous month
        self._att("boundary", date(2026, 4, 1), 9, 8)    # first day
        self._att("boundary", date(2026, 4, 30), 9, 8)   # last day
        self._att("boundary", date(2026, 5, 1), 9, 8)    # next month
        apr = self._row("boundary", "2026-04")
        self.assertEqual(apr["hours"], 16.0)
        self.assertEqual(apr["days_worked"], 2)
        self.assertEqual(apr["total_pay"], 400.0)        # 25 x 16
        self.assertEqual(self._row("boundary", "2026-03")["hours"], 8.0)
        self.assertEqual(self._row("boundary", "2026-05")["hours"], 8.0)

    def test_02_leap_day_and_short_month_stay_in_their_month(self):
        self._att("boundary", date(2028, 2, 29), 9, 8)   # leap day
        self._att("boundary", date(2028, 3, 1), 9, 8)
        self.assertEqual(self._row("boundary", "2028-02")["hours"], 8.0)
        self.assertEqual(self._row("boundary", "2028-03")["hours"], 8.0)
        self._att("boundary", date(2027, 2, 28), 9, 8)   # last day of a 28-day February
        self.assertEqual(self._row("boundary", "2027-02")["hours"], 8.0)
        self.assertEqual(self._row("boundary", "2027-03")["hours"], 0.0)

    def test_03_night_shift_crossing_the_month_end_stays_in_its_work_date_month(self):
        self._att_range("night", date(2026, 4, 30),
                        datetime(2026, 4, 30, 16, 0), datetime(2026, 5, 1, 0, 0))
        self.assertEqual(self._row("night", "2026-04")["hours"], 8.0)
        self.assertEqual(self._row("night", "2026-05")["hours"], 0.0)

    def test_04_invalid_month_is_rejected(self):
        for bad in ("2026-13", "2026-00"):
            r = self.c.get(f"/api/attendance/report?month={bad}", headers=self.h)
            self.assertEqual(r.status_code, 400, bad)

    def test_05_default_month_is_the_current_month(self):
        r = self.c.get("/api/attendance/report", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["month"], clock.today().strftime("%Y-%m"))

    # ------------------------------------------------------------- zero hours

    def test_06_zero_hours_pays_zero(self):
        self._set_user("zero", salary=5200.0)
        row = self._row("zero", "2026-06")
        self.assertEqual(row["hours"], 0.0)
        self.assertEqual(row["days_worked"], 0)
        self.assertEqual(row["hourly_rate"], 25.0)
        self.assertEqual(row["regular_pay"], 0.0)
        self.assertEqual(row["overtime_pay"], 0.0)
        self.assertEqual(row["total_pay"], 0.0)
        self.assertEqual(row["net_pay"], 0.0)

    def test_07_zero_salary_pays_zero_whatever_the_hours(self):
        self._set_user("zero", salary=0.0)
        self._att("zero", date(2027, 6, 3), 9, 8)
        row = self._row("zero", "2027-06")
        self.assertEqual(row["hours"], 8.0)
        self.assertEqual(row["hourly_rate"], 0.0)
        self.assertEqual(row["total_pay"], 0.0)

    def test_08_checkout_before_checkin_is_zero_hours_not_negative(self):
        self._set_user("zero", salary=5200.0)
        self._att_range("zero", date(2027, 5, 4),
                        datetime(2027, 5, 4, 17, 0), datetime(2027, 5, 4, 9, 0))
        row = self._row("zero", "2027-05")
        self.assertEqual(row["hours"], 0.0)
        self.assertEqual(row["total_pay"], 0.0)

    # ------------------------------------------------------------------ bonus

    def test_09_bonus_adds_to_net_pay_only(self):
        self._set_user("bonus", salary=5200.0)
        self._bonus("bonus", "2026-07", 300)
        row = self._row("bonus", "2026-07")
        self.assertEqual(row["total_pay"], 0.0)          # zero hours: bonus is not "earned" pay
        self.assertEqual(row["bonus_amount"], 300.0)
        self.assertEqual(row["net_pay"], 300.0)
        self.assertEqual(row["pay_after_advances"], 0.0)  # by design this field has no bonus in it

    def test_10_bonus_belongs_to_its_own_month(self):
        self._bonus("bonus", "2026-05", 250)
        self.assertEqual(self._row("bonus", "2026-05")["bonus_amount"], 250.0)
        self.assertEqual(self._row("bonus", "2026-04")["bonus_amount"], 0.0)
        self.assertEqual(self._row("bonus", "2026-06")["bonus_amount"], 0.0)

    # ------------------------------------------------ advance larger than pay

    def test_11_advance_bigger_than_pay_makes_net_pay_negative(self):
        self._set_user("advance", salary=2080.0, overtime_limit_hours=None, overtime_multiplier=None)  # 10.00/hour
        self._att("advance", date(2026, 8, 3), 9, 8)     # 80.00 earned
        self._advance("advance", 5000, "2026-08-10", 1, "سلفة كبيرة")
        row = self._row("advance", "2026-08")
        self.assertEqual(row["total_pay"], 80.0)
        self.assertEqual(row["advance_deduction"], 5000.0)
        self.assertEqual(row["pay_after_advances"], -4920.0)
        self.assertEqual(row["net_pay"], -4920.0)        # not clamped at zero
        self.assertEqual(row["advance_outstanding"], 5000.0)
        self.assertEqual(row["net_pay"], round(row["total_pay"] + row["bonus_amount"] - row["advance_deduction"], 2))

    def test_12_advance_equal_to_pay_gives_exactly_zero(self):
        self._set_user("advance", salary=2080.0, overtime_limit_hours=None, overtime_multiplier=None)
        self._att("advance", date(2026, 9, 7), 9, 8)     # 80.00 earned
        self._advance("advance", 80, "2026-09-05", 1, "سلفة مساوية")
        row = self._row("advance", "2026-09")
        self.assertEqual(row["advance_deduction"], 80.0)
        self.assertEqual(row["net_pay"], 0.0)

    def test_13_installments_deduct_in_their_own_month_across_the_year_end(self):
        adv = self._advance("advance", 300, "2026-12-15", 3, "سلفة ٣ أقساط")
        self.assertEqual([i["period"] for i in adv["schedule"]], ["2026-12", "2027-01", "2027-02"])
        for month in ("2026-12", "2027-01", "2027-02"):
            row = self._row("advance", month)
            self.assertEqual(row["advance_deduction"], 100.0, month)
            self.assertEqual(row["net_pay"], -100.0, month)   # no hours in those months
        self.assertEqual(self._row("advance", "2027-03")["advance_deduction"], 0.0)

    def test_14_skipped_month_deducts_nothing_and_moves_the_installment_to_the_end(self):
        lst = self.c.get(f"/api/advances?user_id={self.uid['advance']}", headers=self.h).json()["advances"]
        adv = next(a for a in lst if a["amount"] == 300.0)
        r = self.c.post(f"/api/advances/{adv['id']}/skip", json={"period": "2027-01", "reason": "شهر صعب"},
                        headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        schedule = r.json()["schedule"]
        self.assertEqual([i["period"] for i in schedule].count("2027-01"), 1)   # the skipped row stays
        self.assertIn("2027-03", [i["period"] for i in schedule])               # moved to the end
        self.assertEqual(self._row("advance", "2027-01")["advance_deduction"], 0.0)
        self.assertEqual(self._row("advance", "2027-03")["advance_deduction"], 100.0)
        self.assertEqual(r.json()["outstanding"], 300.0)

    def test_15_bonus_and_advance_together_follow_net_pay_formula(self):
        self._set_user("bonus", salary=2080.0, overtime_limit_hours=None, overtime_multiplier=None)
        self._att("bonus", date(2027, 6, 2), 9, 8)       # 80.00 earned
        self._bonus("bonus", "2027-06", 50)
        self._advance("bonus", 200, "2027-06-01", 1, "سلفة")
        row = self._row("bonus", "2027-06")
        self.assertEqual(row["total_pay"], 80.0)
        self.assertEqual(row["bonus_amount"], 50.0)
        self.assertEqual(row["advance_deduction"], 200.0)
        self.assertEqual(row["net_pay"], -70.0)          # 80 + 50 - 200
        self.assertEqual(row["net_pay"], round(row["total_pay"] + row["bonus_amount"] - row["advance_deduction"], 2))

    # -------------------------------------------------- overtime / hour limits

    def test_16_hours_exactly_at_the_limit_are_all_regular(self):
        self._set_user("ot", salary=5200.0, overtime_limit_hours=20.0, overtime_multiplier=1.5)
        self._att("ot", date(2026, 10, 5), 9, 8)
        self._att("ot", date(2026, 10, 6), 9, 8)
        self._att("ot", date(2026, 10, 7), 9, 4)         # 20 hours exactly
        row = self._row("ot", "2026-10")
        self.assertEqual(row["hours"], 20.0)
        self.assertEqual(row["overtime_paid_hours"], 0.0)
        self.assertEqual(row["regular_pay"], 500.0)
        self.assertEqual(row["overtime_pay"], 0.0)
        self.assertEqual(row["total_pay"], 500.0)

    def test_17_one_hour_past_the_limit_is_overtime(self):
        self._set_user("ot", salary=5200.0, overtime_limit_hours=20.0, overtime_multiplier=1.5)
        self._att("ot", date(2026, 11, 2), 9, 8)
        self._att("ot", date(2026, 11, 3), 9, 8)
        self._att("ot", date(2026, 11, 4), 9, 5)         # 21 hours
        row = self._row("ot", "2026-11")
        self.assertEqual(row["hours"], 21.0)
        self.assertEqual(row["overtime_paid_hours"], 1.0)
        self.assertEqual(row["regular_pay"], 500.0)
        self.assertEqual(row["overtime_pay"], 37.5)      # 25 x 1.5 x 1
        self.assertEqual(row["total_pay"], 537.5)

    def test_18_zero_hour_limit_behaves_like_no_limit(self):
        """Quirk pinned on purpose: `overtime_limit_hours = 0` is read as "unset", not "no overtime"."""
        self._set_user("ot", salary=5200.0, overtime_limit_hours=None, overtime_multiplier=1.5)
        self._att("ot", date(2026, 12, 1), 9, 8)
        self._att("ot", date(2026, 12, 2), 9, 8)
        self._att("ot", date(2026, 12, 3), 9, 8)
        self._att("ot", date(2026, 12, 4), 9, 6)         # 30 hours, no limit set
        unset = self._row("ot", "2026-12")
        self.assertEqual(unset["overtime_paid_hours"], 0.0)
        self.assertEqual(unset["total_pay"], 750.0)
        self._set_user("ot", overtime_limit_hours=0.0)
        zero = self._row("ot", "2026-12")
        self.assertEqual(zero["overtime_paid_hours"], 0.0)   # a limit of 0 does not make 30h overtime
        self.assertEqual(zero["total_pay"], 750.0)

    def test_19_total_pay_matches_the_sum_of_its_rounded_components(self):
        """total_pay is the sum of the rounded lines (was a cent off: unrounded parts were summed).

        salary 2000 -> 9.615384.../hour; 1 regular hour = 9.62, 2 overtime hours x 1.5 = 28.85,
        sum 38.47, but total_pay rounds the unrounded 38.4615 to 38.46. The payslip prints the lines
        and net pay from total_pay, so its lines are a cent off its own total.
        """
        self._set_user("ot", salary=2000.0, overtime_limit_hours=1.0, overtime_multiplier=1.5)
        self._att("ot", date(2027, 3, 2), 9, 3)          # 1 regular hour + 2 overtime hours
        row = self._row("ot", "2027-03")
        self.assertEqual(row["regular_pay"], 9.62)
        self.assertEqual(row["overtime_pay"], 28.85)
        self.assertEqual(row["total_pay"], round(row["regular_pay"] + row["overtime_pay"], 2))


if __name__ == "__main__":
    unittest.main()
