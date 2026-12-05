"""A fixed monthly allowance: part of gross, never deducted, its own line on the sheet, 0 by default, and frozen in
the payroll snapshot with the rest of the pay so a locked month never gains one afterwards. Isolated temporary SQLite
database."""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_allow_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'allow.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, PayrollPayment, PayrollSnapshot, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

LIVE = "2026-03"   # nothing is locked here: the live report
LOCKED = "2026-02"  # the month the snapshot tests lock


class AllowanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            cls.paid = db.query(User).filter(User.username == "cashier").first()
            cls.paid.salary, cls.paid.shift_schedule, cls.paid.weekly_off = 4160.0, "09:00-17:00", "friday"
            cls.plain = db.query(User).filter(User.username == "pharmacist").first()
            cls.plain.salary, cls.plain.shift_schedule, cls.plain.weekly_off = 4160.0, "09:00-17:00", "friday"
            for uid in (cls.paid.id, cls.plain.id):
                branch = db.query(User).filter(User.id == uid).one().branch_id
                for day in (3,):
                    start = datetime(2026, 3, day, 9, 0)
                    db.add(Attendance(user_id=uid, branch_id=branch, work_date=date(2026, 3, day), check_in=start,
                                      check_out=start.replace(hour=17), shift_name="x", status="present", source="manual"))
                feb = datetime(2026, 2, 3, 9, 0)
                db.add(Attendance(user_id=uid, branch_id=branch, work_date=date(2026, 2, 3), check_in=feb,
                                  check_out=feb.replace(hour=17), shift_name="x", status="present", source="manual"))
            db.commit()
            cls.ids = {"paid": cls.paid.id, "plain": cls.plain.id}
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"), "shift": ("shift", "shift123")})
        cls.set_allowance(cls.ids["paid"], 1200.0)  # the allowance is set on the employee, like the salary

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def set_allowance(cls, uid, amount, headers=None):
        r = cls.c.put(f"/api/users/{uid}", headers=headers or cls.h["admin"], json={"allowance": amount})
        assert r.status_code == 200, r.text
        return r

    def row(self, who, month=LIVE):
        r = self.c.get(f"/api/attendance/report?month={month}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return [e for e in r.json()["employees"] if e["user_id"] == self.ids[who]][0]

    def test_a_the_allowance_is_its_own_earnings_line_and_part_of_gross(self):
        e = self.row("paid")
        self.assertEqual(e["allowance_amount"], 1200.0)
        self.assertEqual(e["regular_pay"], 160.0)          # 8 hours at 20.00, untouched by the allowance
        self.assertEqual(e["total_pay"], 1360.0)           # regular + overtime + allowance
        self.assertEqual(e["net_pay"], round(e["total_pay"] + e.get("bonus_amount", 0) - e["advance_deduction"]
                                             - e["insurance_employee"] - e["income_tax"], 2))
        # the allowance is never deducted: it is not in the advance lines and does not reduce the net
        self.assertGreater(e["net_pay"], e["total_pay"] - e["insurance_employee"] - e["income_tax"] - e["advance_deduction"] - 0.01)

    def test_b_an_employee_with_no_allowance_keeps_exactly_the_same_net(self):
        e = self.row("plain")
        self.assertEqual(e["allowance_amount"], 0.0)
        self.assertEqual(e["total_pay"], round(e["regular_pay"] + e["overtime_pay"], 2))  # identical to before the feature
        self.assertEqual(e["net_pay"], round(e["total_pay"] + e.get("bonus_amount", 0) - e["advance_deduction"]
                                             - e["insurance_employee"] - e["income_tax"], 2))

    def test_c_the_allowance_is_owner_only_and_on_the_sheet(self):
        r = self.c.put(f"/api/users/{self.ids['paid']}", headers=self.h["cashier"], json={"allowance": 5000})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.row("paid")["allowance_amount"], 1200.0)  # refused, nothing changed
        import io
        from openpyxl import load_workbook
        x = self.c.get(f"/api/payroll/payslips?month={LIVE}&fmt=xlsx&lang=en", headers=self.h["admin"])
        self.assertEqual(x.status_code, 200, x.text)
        rows = list(load_workbook(io.BytesIO(x.content)).active.iter_rows(values_only=True))
        head = rows[0]
        self.assertIn("Allowance", head)
        mine = [r for r in rows[1:] if r[0] in ("عمر خالد", "Omar Khaled")][0]
        self.assertEqual(mine[head.index("Allowance")], 1200.0)
        self.assertEqual(mine[head.index("Net pay")], round(mine[head.index("Regular pay")] + mine[head.index("Overtime pay")]
                                                             + 1200.0 + mine[head.index("Bonus")] - mine[head.index("Advance deduction")]
                                                             - mine[head.index("Insurance")] - mine[head.index("Income tax")], 2))

    def test_z1_an_allowance_changed_mid_month_applies_to_the_whole_month_like_a_salary_change(self):
        # same rule as a salary change: until the month is locked, the report and the run use the current value
        self.assertEqual(self.row("paid", LOCKED)["allowance_amount"], 1200.0)
        self.set_allowance(self.ids["paid"], 900.0)
        e = self.row("paid", LOCKED)
        self.assertEqual(e["allowance_amount"], 900.0)
        self.assertEqual(e["total_pay"], 1060.0)  # 160 regular + 900, the whole month, not a part of it

    def test_z2_a_locked_month_never_gains_an_allowance_added_afterwards(self):
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h["admin"], json={"month": LOCKED, "note": ""}).status_code, 200)
        run = self.c.post("/api/payroll/run", headers=self.h["admin"], json={"month": LOCKED, "payment_method": "bank_transfer"})
        self.assertEqual(run.status_code, 200, run.text)
        db = SessionLocal()
        try:
            before = db.query(PayrollPayment).filter(PayrollPayment.month == LOCKED).order_by(PayrollPayment.user_id).all()
            before_paid = {p.user_id: p.amount for p in before}
            snap = db.query(PayrollSnapshot).filter(PayrollSnapshot.month == LOCKED, PayrollSnapshot.user_id == self.ids["paid"]).one()
            before_data = json.loads(snap.data)
        finally:
            db.close()
        self.assertEqual(before_data["allowance_amount"], 900.0)

        self.set_allowance(self.ids["paid"], 5000.0)  # after the lock and after the run

        again = self.c.post("/api/payroll/run", headers=self.h["admin"], json={"month": LOCKED, "payment_method": "bank_transfer"})
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["paid_now"], 0)  # already paid: nothing is paid twice
        db = SessionLocal()
        try:
            after = {p.user_id: p.amount for p in db.query(PayrollPayment).filter(PayrollPayment.month == LOCKED).all()}
            snap = db.query(PayrollSnapshot).filter(PayrollSnapshot.month == LOCKED, PayrollSnapshot.user_id == self.ids["paid"]).one()
            after_data = json.loads(snap.data)
        finally:
            db.close()
        self.assertEqual(after, before_paid)                       # the paid run did not change
        self.assertEqual(after_data["allowance_amount"], 900.0)     # the snapshot kept its own number
        self.assertEqual(after_data, before_data)
        st = self.c.get(f"/api/payroll/run?month={LOCKED}", headers=self.h["admin"]).json()
        locked_row = [e for e in st["employees"] if e["user_id"] == self.ids["paid"]][0]
        # an old month reads its own stored number: the run's net still carries the 900 allowance, not the 5000
        self.assertEqual(locked_row["net_pay"], round(900.0 + 160.0 + before_data.get("bonus_amount", 0) - before_data.get("advance_deduction", 0)
                                                      - before_data.get("insurance_employee", 0) - before_data.get("income_tax", 0), 2))


if __name__ == "__main__":
    unittest.main()
