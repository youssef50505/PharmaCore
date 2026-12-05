"""What a non-owner sees on the hours page. The attendance facts (days, late, absent) are the manager's to see; every
money figure (pay, absence pay, allowance, salary, deductions, net) belongs to the owner and must not be in the
response, so the page cannot show what the payload does not carry. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_hours_nonowner_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'h.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

MONEY_KEYS = {"salary", "hourly_rate", "regular_pay", "overtime_pay", "total_pay", "absence_pay", "allowance_amount", "bonus_amount",
              "advance_deduction", "insurance_employee", "income_tax", "net_pay", "pay_after_advances", "month_sales"}


class HoursReportNonOwner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Attendance).delete()
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.shift_schedule, u.weekly_off, u.allowance = 4160.0, "09:00-17:00", "friday", 1200.0
            start = datetime(2026, 3, 3, 9, 0)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=date(2026, 3, 3), check_in=start,
                              check_out=start.replace(hour=17), shift_name="x", status="present", source="manual"))
            db.commit()
            cls.uid = u.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "shift": ("shift", "shift123"), "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_manager_sees_the_attendance_but_no_money(self):
        r = self.c.get("/api/attendance/report?month=2026-03", headers=self.h["shift"])
        self.assertEqual(r.status_code, 200, r.text)
        row = [e for e in r.json()["employees"] if e["user_id"] == self.uid][0]
        self.assertEqual(row["days_worked"], 1)
        self.assertIn("absent_count", row)
        self.assertEqual(sorted(MONEY_KEYS & set(row)), [], "money figures leaked to a non-owner")
        # the owner sees them, so the test is not vacuous
        owner = [e for e in self.c.get("/api/attendance/report?month=2026-03", headers=self.h["admin"]).json()["employees"] if e["user_id"] == self.uid][0]
        self.assertEqual(owner["allowance_amount"], 1200.0)
        self.assertIn("absence_pay", owner)

    def test_the_payslip_sheet_is_owner_only(self):
        for who in ("shift", "cashier"):
            r = self.c.get("/api/payroll/payslips?month=2026-03", headers=self.h[who])
            self.assertEqual(r.status_code, 403, (who, r.status_code))
        self.assertEqual(self.c.get("/api/payroll/payslips?month=2026-03", headers=self.h["admin"]).status_code, 200)


if __name__ == "__main__":
    unittest.main()
