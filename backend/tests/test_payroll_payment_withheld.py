"""A payroll run records what was withheld from each pay (migration 0076), hand-computed: gross 5080.00, insurance 558.80,
income tax 352.12, advance installment 300.00, net 3869.08. The advance part counts only for advances whose own cash
movement is posted. Isolated temporary SQLite database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_payroll_withheld_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pw.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, EmployeeAdvance, PayrollPayment, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402
from support import dec_map  # noqa: E402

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



class PayrollWithheld(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            cls.ids = {}
            for key, username in (("posted", "cashier"), ("manual", "pharmacist")):
                u = db.query(User).filter(User.username == username).first()
                u.salary, u.shift_schedule, u.weekly_off = 4160.0, "09:00-17:00", "friday"
                u.created_at = datetime(2026, 3, 1)
                u.allowance = 0.0
                u.overtime_limit_hours, u.overtime_multiplier = 200.0, 1.5
                u.allowance = 500.0
                for d in scheduled():
                    start = datetime.combine(d, datetime.min.time()).replace(hour=9)
                    db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start,
                                      check_out=start + timedelta(hours=8), shift_name="x", status="present", source="manual"))
                cls.ids[key] = u.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})["admin"]
        assert cls.c.put("/api/settings", json={"settings": RATES}, headers=cls.h).status_code == 200
        for key in ("posted", "manual"):
            r = cls.c.post("/api/advances", headers=cls.h, json={"user_id": cls.ids[key], "amount": 600.0, "advance_date": "2026-03-10", "installments": 2})
            assert r.status_code == 200, r.text
            db = SessionLocal()
            try:
                # an advance created now posts its own cash movement; the other one is an older advance that does not
                db.get(EmployeeAdvance, r.json()["id"]).ledger_booked = (key == "posted")
                db.commit()
            finally:
                db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def payment(self, who):
        db = SessionLocal()
        try:
            p = db.query(PayrollPayment).filter(PayrollPayment.month == MONTH, PayrollPayment.user_id == self.ids[who]).one()
            return {k: getattr(p, k) for k in ("amount", "gross_amount", "insurance_withheld", "tax_withheld", "advance_booked")}
        finally:
            db.close()

    def test_a_a_run_records_gross_insurance_tax_and_the_posted_part_of_the_advance(self):
        c, h = self.c, self.h
        self.assertEqual(c.post("/api/payroll/lock", headers=h, json={"month": MONTH, "note": ""}).status_code, 200)
        self.assertEqual(c.post("/api/payroll/run", headers=h, json={"month": MONTH, "payment_method": "bank_transfer"}).status_code, 200)
        # both: 200 h x 20.00 + 16 h x 20.00 x 1.5 + 500 allowance = 4980.00 gross pay; insurance 11% of 4980.00 = 547.80;
        # tax (4980.00 - 547.80 - 1000) x 10% = 343.22; advance 300.00; net 4980.00 - 300.00 - 547.80 - 343.22 = 3788.98
        posted = self.payment("posted")
        self.assertEqual(dec_map(posted), dec_map({"amount": 3788.98, "gross_amount": 4980.0, "insurance_withheld": 547.80, "tax_withheld": 343.22, "advance_booked": 300.0}))
        # the advance of the other employee was entered by hand: its installment is not part of the booked amounts
        manual = self.payment("manual")
        self.assertEqual(dec_map(manual), dec_map({"amount": 3788.98, "gross_amount": 4980.0, "insurance_withheld": 547.80, "tax_withheld": 343.22, "advance_booked": 0.0}))
        # the whole pay adds up: net + insurance + tax + the whole installment = gross
        self.assertEqual(round(3788.98 + 547.80 + 343.22 + 300.0, 2), 4980.0)


if __name__ == "__main__":
    unittest.main()
