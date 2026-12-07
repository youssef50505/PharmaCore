"""#2017: the monthly allowance is an earning the payslip prints, so it is inside total pay on every path.

A month with no attendance rows paid the whole salary and dropped the allowance; a leaver's or a joiner's pro rata
month dropped it too, because the pro rata figure was written straight into total_pay instead of the total being
summed from the lines. The paper showed "Allowance 500.00" above a net that never contained it.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_allow_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'allow.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AllowanceInTotalPay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.uid = db.query(User).filter(User.username == "cashier").first().id
            u = db.get(User, cls.uid)
            u.salary, u.allowance = 5000.00, 500.00
            u.shift_schedule = "Morning (09:00 - 17:00)"
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def row(self, month):
        r = self.c.get(f"/api/attendance/report?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return next(e for e in r.json()["employees"] if e["user_id"] == self.uid)

    def test_a_month_with_no_attendance_pays_the_salary_plus_the_allowance(self):
        e = self.row("2026-08")  # a month the demo has no attendance in
        self.assertTrue(e["full_salary_no_attendance"], e)
        self.assertEqual(Decimal(str(e["regular_pay"])), Decimal("5000.00"))
        self.assertEqual(Decimal(str(e["allowance_amount"])), Decimal("500.00"))
        self.assertEqual(Decimal(str(e["total_pay"])), Decimal("5500.00"),
                         "the allowance is an earning: total pay is the sum of the lines the slip prints")

    def test_a_leavers_pro_rata_month_carries_the_pro_rated_allowance(self):
        with SessionLocal() as db:
            u = db.get(User, self.uid)
            u.termination_date = date(2026, 6, 15)
            db.commit()
        try:
            e = self.row("2026-06")
            self.assertTrue(e["pro_rata"], e)
            days, scheduled = Decimal(str(e["pro_rata_days"])), Decimal(str(e["pro_rata_scheduled_days"]))
            self.assertGreater(days, 0)
            self.assertEqual(Decimal(str(e["allowance_amount"])),
                             (Decimal("500.00") * days / scheduled).quantize(Decimal("0.01")),
                             "the allowance follows the same days the salary does")
            self.assertEqual(Decimal(str(e["total_pay"])),
                             (Decimal(str(e["regular_pay"])) + Decimal(str(e["allowance_amount"]))).quantize(Decimal("0.01")))
        finally:
            with SessionLocal() as db:
                u = db.get(User, self.uid)
                u.termination_date = None
                db.commit()
