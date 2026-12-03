"""Settling a month never marks an advance installment as recovered when payroll withheld nothing.

With employee insurance on, a payslip can have pay 160, installment 150 and insurance 17.60: net is negative, the run
pays nobody. Settle only compared the installment with pay + bonus (160) and marked all 150 recovered, but only 142.40
was left after insurance, so 7.60 the employee owes vanished. Same class as issue 447 (installments above pay + bonus)."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_advstat_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'as.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AdvanceSettleStatutoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        d = (clock.today().replace(day=1) - timedelta(days=1)).replace(day=10)
        cls.month = d.strftime("%Y-%m")
        with SessionLocal() as db:
            seed_database(db)
            db.query(Attendance).delete()
            for u in db.query(User).all():
                u.salary = 0.0
            u = db.query(User).filter(User.username == "cashier").first()
            u.salary, u.shift_schedule = 4160.0, "09:00-17:00"
            start = datetime.combine(d, datetime.min.time()).replace(hour=9)
            db.add(Attendance(user_id=u.id, branch_id=u.branch_id, work_date=d, check_in=start, check_out=start + timedelta(hours=8),
                              shift_name="x", status="present", source="manual"))
            db.commit()
            cls.uid = u.id
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_unwithheld_installment_is_carried_not_lost(self):
        r = self.c.put("/api/settings", json={"settings": {"payroll_insurance_employee_pct": "11", "payroll_insurance_employer_pct": "0"}}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/advances", json={"user_id": self.uid, "amount": 150, "advance_date": f"{self.month}-05", "installments": 1, "note": "x"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        adv_id = r.json()["id"]
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h, json={"month": self.month, "note": ""}).status_code, 200)
        run = self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month, "payment_method": "bank_transfer"}).json()
        self.assertEqual(run["paid_now"], 0)  # net is negative: nothing paid, nothing withheld
        s = self.c.post("/api/advances/settle", headers=self.h, json={"period": self.month})
        self.assertEqual(s.status_code, 200, s.text)
        adv = next(a for a in self.c.get("/api/advances", headers=self.h).json()["advances"] if a["id"] == adv_id)
        # pay 160 less insurance 17.60 leaves 142.40 to recover; the other 7.60 is carried to the end of the schedule
        self.assertEqual(s.json()["total"], 142.4)
        self.assertEqual(s.json()["carried_total"], 7.6)
        self.assertEqual(adv["outstanding"], 7.6)
        self.assertEqual(adv["status"], "active")


if __name__ == "__main__":
    unittest.main()
