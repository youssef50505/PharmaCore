"""A drawer counted in an accounting month that has been closed must not move: reopening it wipes the stored count,
and a correction changes the day's unexplained variance, both after the owner froze that month. Both answer 409
`period_closed` until the month is reopened (with a reason). A shift from an open month still reopens as before."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closed_shift_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ClosedMonthShiftLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def counted_shift(self, when):
        with mock.patch("app.core.clock.now", return_value=when):
            r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 300.0})
            self.assertEqual(r.status_code, 200, r.text)
            sid = r.json()["id"]
            r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h,
                            json={"counted_cash": 290.0, "difference_reason": "short ten", "notes": ""})
            self.assertEqual(r.status_code, 200, r.text)
        return sid

    def stored(self, sid):
        db = SessionLocal()
        try:
            s = db.get(Shift, sid)
            return s.status, float(s.counted_cash) if s.counted_cash is not None else None
        finally:
            db.close()

    def test_reopen_and_correction_are_refused_in_a_closed_month_and_allowed_after_the_month_reopens(self):
        today = clock.today()
        prev = today.replace(day=1) - timedelta(days=1)
        month = f"{prev.year:04d}-{prev.month:02d}"
        sid = self.counted_shift(datetime(prev.year, prev.month, 15, 12, 0))
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "month end"})
        self.assertEqual(r.status_code, 200, r.text)

        r = self.c.post(f"/api/shifts/{sid}/reopen", headers=self.h, json={"reason": "recount please"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        r = self.c.post(f"/api/shifts/{sid}/corrections", headers=self.h,
                        json={"correction_type": "drawer_short", "adjustment_amount": -10, "reason": "found the ten"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed")
        self.assertIn("accounting month is closed", r.json()["detail"])  # names the lock
        # not the owner: the owner-only refusal fires first and says so, the closed month is never the answer
        ph = self.c.post("/api/auth/login", json={"username": "pharmacist", "password": "pharma123"}).json()["access_token"]
        hp = {"Authorization": f"Bearer {ph}"}
        r = self.c.post(f"/api/shifts/{sid}/reopen", headers=hp, json={"reason": "recount please"})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "shift_owner_only"), r.text)
        r = self.c.post(f"/api/shifts/{sid}/corrections", headers=hp,
                        json={"correction_type": "drawer_short", "adjustment_amount": -10, "reason": "found the ten"})
        self.assertEqual((r.status_code, r.json()["code"]), (403, "shift_owner_only"), r.text)
        self.assertEqual(self.stored(sid), ("closed", 290.0))  # nothing moved
        self.assertEqual(self.c.get(f"/api/shifts/{sid}/corrections", headers=self.h).json()["corrections"], [])

        r = self.c.post(f"/api/ledger/periods/{month}/reopen", headers=self.h, json={"reason": "owner recount"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/shifts/{sid}/corrections", headers=self.h,
                        json={"correction_type": "drawer_short", "adjustment_amount": -10, "reason": "found the ten"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/shifts/{sid}/reopen", headers=self.h, json={"reason": "recount please"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h,
                        json={"counted_cash": 290.0, "difference_reason": "short ten", "notes": ""})
        self.assertEqual(r.status_code, 200, r.text)  # leave the drawer free for the next test

    def test_a_shift_from_an_open_month_still_reopens(self):
        sid = self.counted_shift(clock.now())
        r = self.c.post(f"/api/shifts/{sid}/reopen", headers=self.h, json={"reason": "recount please"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.stored(sid)[0], "open")
        r = self.c.post(f"/api/shifts/{sid}/close", headers=self.h,
                        json={"counted_cash": 290.0, "difference_reason": "short ten", "notes": ""})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
