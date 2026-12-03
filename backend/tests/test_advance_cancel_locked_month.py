"""An advance cannot be cancelled while a locked payroll month already withheld its installment and is not settled:
the withheld money would count as forgiven. Settle first, then cancel the rest."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_advcancel_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ac.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AdvanceCancelLockedMonth(unittest.TestCase):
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

    def test_cancel_after_locked_payroll_needs_settle_first(self):
        r = self.c.post("/api/advances", json={"user_id": self.uid, "amount": 100, "advance_date": f"{self.month}-05", "installments": 1, "note": "x"}, headers=self.h)
        adv = r.json()["id"]
        self.assertEqual(self.c.post("/api/payroll/lock", headers=self.h, json={"month": self.month, "note": ""}).status_code, 200)
        self.assertEqual(self.c.post("/api/payroll/run", headers=self.h, json={"month": self.month, "payment_method": "bank_transfer"}).status_code, 200)
        c = self.c.post(f"/api/advances/{adv}/cancel", headers=self.h, json={"reason": "forgive"})
        self.assertEqual(c.status_code, 409, c.text)
        self.assertEqual(c.json()["code"], "advance_unsettled_locked_month")
        # settle records what payroll withheld; the advance is then fully repaid, nothing is left to cancel
        s = self.c.post("/api/advances/settle", headers=self.h, json={"period": self.month})
        self.assertEqual(s.status_code, 200, s.text)
        self.assertEqual(s.json()["total"], 100.0)
        row = next(a for a in self.c.get("/api/advances", headers=self.h).json()["advances"] if a["id"] == adv)
        self.assertEqual(row["status"], "settled")

    def test_cancel_without_a_locked_month_still_works(self):
        nxt = (clock.today().replace(day=1) + timedelta(days=40)).strftime("%Y-%m")
        r = self.c.post("/api/advances", json={"user_id": self.uid, "amount": 90, "advance_date": f"{nxt}-05", "installments": 3, "note": "y"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        c = self.c.post(f"/api/advances/{r.json()['id']}/cancel", headers=self.h, json={"reason": "x"})
        self.assertEqual(c.status_code, 200, c.text)


if __name__ == "__main__":
    unittest.main()
