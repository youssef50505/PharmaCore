"""One month of payroll worked by hand, every line pinned to arithmetic done here and not to another code path.
March 2026: Fridays off, 27 scheduled days, 4160.00 salary / 208 = 20.00 an hour. Insurance 11% (employer 12%) of gross,
tax 0% to 1000.00 and 10% above it, on gross minus the employee's insurance. Then the month is locked and every figure
that fed the payslip is changed: the payslip and the money paid do not move. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_hand_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ph.db').as_posix()}"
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


class PayrollMonthByHand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            cls.ids = {}
            for key, username, skip in (("full", "cashier", None), ("absent", "pharmacist", ABSENT), ("toggle", "shift", ABSENT)):
                u = db.query(User).filter(User.username == username).first()
                u.salary, u.shift_schedule, u.weekly_off = 4160.0, "09:00-17:00", "friday"
                u.created_at = datetime(2026, 3, 1)
                u.allowance = 0.0
                if key == "full":
                    u.overtime_limit_hours, u.overtime_multiplier = 200.0, 1.5
                for d in scheduled():
                    if d == skip:
                        continue
                    start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                    db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start,
                                      check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
                cls.ids[key] = u.id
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

    def put_user(self, who, **fields):
        r = self.c.put(f"/api/users/{self.ids[who]}", headers=self.h, json=fields)
        self.assertEqual(r.status_code, 200, r.text)

    def pin(self, e, **want):
        for k, v in want.items():
            self.assertEqual(dec(e[k]), dec(v), f"{k}: got {e[k]}, hand-computed {v}")

    def test_a_a_full_month_with_overtime_allowance_bonus_and_an_advance(self):
        self.put_user("full", allowance=500.0)
        self.assertEqual(self.c.put("/api/payroll/bonus", headers=self.h, json={"user_id": self.ids["full"], "month": MONTH, "amount": 100.0}).status_code, 200)
        r = self.c.post("/api/advances", headers=self.h, json={"user_id": self.ids["full"], "amount": 600.0, "advance_date": "2026-03-10", "installments": 2})
        self.assertEqual(r.status_code, 200, r.text)
        e = self.row("full")
        # 27 days x 8 h = 216 h; his limit is 200 h, so 16 h are overtime at 1.5
        self.pin(e, hours=216.0, hourly_rate=20.0, overtime_paid_hours=16.0, absent_count=0, absence_pay=0.0,
                 regular_pay=4000.0,           # 200 x 20.00
                 overtime_pay=480.0,           # 16 x 20.00 x 1.5
                 allowance_amount=500.0,
                 total_pay=4980.0,             # 4000 + 480 + 500
                 bonus_amount=100.0,           # gross 5080.00
                 advance_deduction=300.0,      # March installment of 600 over 2
                 insurance_employee=558.80,    # 11% of 5080.00
                 insurance_employer=609.60,    # 12% of 5080.00
                 income_tax=352.12,            # (5080.00 - 558.80 - 1000) x 10%
                 net_pay=3869.08)              # 5080.00 - 300 - 558.80 - 352.12

    def test_b_an_absence_mid_month_leaves_the_day_out_once(self):
        e = self.row("absent")
        # 26 days x 8 h = 208 h x 20.00. The 17th is not paid and is not subtracted a second time
        self.pin(e, hours=208.0, absent_count=1, absent_days=[ABSENT.isoformat()], absence_hours=8.0,
                 absence_pay=160.0,            # 8 x 20.00, shown only
                 regular_pay=4160.0, overtime_pay=0.0, allowance_amount=0.0, total_pay=4160.0,
                 advance_deduction=0.0,
                 insurance_employee=457.60,    # 11% of 4160.00
                 income_tax=270.24,            # (4160.00 - 457.60 - 1000) x 10%
                 net_pay=3432.16)              # 4160.00 - 457.60 - 270.24

    def test_c_an_allowance_set_and_cleared_inside_the_month_counts_whole_or_not_at_all(self):
        self.assertEqual(self.row("toggle")["net_pay"], 3432.16)             # same month as b, no allowance yet
        self.put_user("toggle", allowance=1200.0)
        self.pin(self.row("toggle"), allowance_amount=1200.0,
                 total_pay=5360.0,             # 4160 + 1200
                 insurance_employee=589.60,    # 11% of 5360.00
                 income_tax=377.04,            # (5360.00 - 589.60 - 1000) x 10%
                 net_pay=4393.36)              # 5360.00 - 589.60 - 377.04
        self.put_user("toggle", allowance=0.0)
        self.pin(self.row("toggle"), allowance_amount=0.0, total_pay=4160.0, insurance_employee=457.60,
                 income_tax=270.24, net_pay=3432.16)                          # back to the first figures, nothing left over

    def test_z_after_the_lock_nothing_that_fed_the_payslip_moves_the_payslip_or_the_money_paid(self):
        c, h = self.c, self.h
        self.assertEqual(c.post("/api/payroll/lock", headers=h, json={"month": MONTH, "note": ""}).status_code, 200)
        run = c.post("/api/payroll/run", headers=h, json={"month": MONTH, "payment_method": "bank_transfer"})
        self.assertEqual(run.status_code, 200, run.text)

        def paid():
            db = SessionLocal()
            try:
                return {p.user_id: p.amount for p in db.query(PayrollPayment).filter(PayrollPayment.month == MONTH).all()}
            finally:
                db.close()

        before_paid = paid()
        self.assertEqual(dec(before_paid[self.ids["full"]]), dec(3869.08))
        self.assertEqual(dec(before_paid[self.ids["absent"]]), dec(3432.16))
        self.assertEqual(dec(before_paid[self.ids["toggle"]]), dec(3432.16))

        # every input to the payslip, changed after the lock
        self.put_user("full", salary=9999.0, allowance=7777.0)
        self.put_user("absent", salary=1.0, shift_schedule="10:00-12:00")
        self.assertEqual(c.put("/api/settings", json={"settings": {**RATES, "payroll_insurance_employee_pct": "50"}}, headers=h).status_code, 200)
        refused = c.put("/api/payroll/bonus", headers=h, json={"user_id": self.ids["full"], "month": MONTH, "amount": 5000.0})
        self.assertEqual(refused.status_code, 409)
        late_advance = c.post("/api/advances", headers=h, json={"user_id": self.ids["full"], "amount": 400.0, "advance_date": "2026-03-20", "installments": 1})
        self.assertEqual(late_advance.status_code, 409)

        e = self.row("full")
        self.pin(e, total_pay=4980.0, allowance_amount=500.0, bonus_amount=100.0, advance_deduction=300.0,
                 insurance_employee=558.80, income_tax=352.12, net_pay=3869.08)
        e = self.row("absent")
        self.pin(e, total_pay=4160.0, absent_count=1, absence_pay=160.0, insurance_employee=457.60, income_tax=270.24, net_pay=3432.16)
        again = c.post("/api/payroll/run", headers=h, json={"month": MONTH, "payment_method": "bank_transfer"})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["paid_now"], 0)
        self.assertEqual(paid(), before_paid)
        import io
        from openpyxl import load_workbook
        x = c.get(f"/api/payroll/payslips?month={MONTH}&fmt=xlsx&lang=en", headers=h)
        self.assertEqual(x.status_code, 200, x.text)
        rows = list(load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True))
        head = rows[0]
        mine = [r for r in rows[1:] if r[0] in ("عمر خالد", "Omar Khaled")][0]
        self.assertEqual(dec(mine[head.index("Net pay")]), dec(3869.08))
        self.assertEqual(dec(mine[head.index("Allowance")]), dec(500.0))
        self.assertEqual(dec(mine[head.index("Insurance")]), dec(558.80))
        self.assertEqual(dec(mine[head.index("Income tax")]), dec(352.12))

if __name__ == "__main__":
    unittest.main()
