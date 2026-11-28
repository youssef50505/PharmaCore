"""Closing a shift ends the sessions of the other shift members (shared-device mode)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_scs_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'scs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from sqlalchemy import text  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftHandover, ShiftMember, SystemSetting, WorkSession  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ShiftCloseSessions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def run_case(self, mode):
        db = SessionLocal()
        for _t in ("audit_logs", "sales", "expenses", "supplier_payments", "stock_movements", "cash_out_requests"):
            db.execute(text(f"UPDATE {_t} SET session_id = NULL"))
        db.execute(text("UPDATE shifts SET opened_session_id = NULL, closed_session_id = NULL"))
        db.query(WorkSession).delete(); db.query(ShiftHandover).delete(); db.query(ShiftMember).delete(); db.query(Shift).delete()
        db.merge(SystemSetting(key="shared_device_mode", value=mode))
        db.commit(); db.close()
        hs, ids = {}, {}
        for name, (u, p) in {"sm": ("shift", "shift123"), "ph": ("pharmacist", "pharma123"), "ca": ("cashier", "cash123")}.items():
            r = self.c.post("/api/auth/login", json={"username": u, "password": p}, headers={"X-Device-Id": "pc1"})
            hs[name] = {"Authorization": f"Bearer {r.json()['access_token']}", "X-Device-Id": "pc1"}
            ids[name] = r.json()["user"]["id"]
        r = self.c.post("/api/shifts/open", json={"opening_cash": 100, "member_ids": [ids["ph"], ids["ca"]]}, headers=hs["sm"])
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        r = self.c.post(f"/api/shifts/{sid}/close", json={"counted_cash": 100}, headers=hs["sm"])
        self.assertEqual(r.status_code, 200, r.text)
        self.last_response = r.json()
        db = SessionLocal()
        try:
            return {n: db.query(WorkSession).filter(WorkSession.user_id == i).order_by(WorkSession.id.desc()).first() for n, i in ids.items()}, \
                   {n: (x.status if x else None) for n, x in {n: db.query(WorkSession).filter(WorkSession.user_id == i).order_by(WorkSession.id.desc()).first() for n, i in ids.items()}.items()}, \
                   {n: (x.end_reason if x else None) for n, x in {n: db.query(WorkSession).filter(WorkSession.user_id == i).order_by(WorkSession.id.desc()).first() for n, i in ids.items()}.items()}
        finally:
            db.close()

    def test_shared_mode_closes_other_members_only(self):
        _, status, reason = self.run_case("true")
        self.assertEqual(status["sm"], "open")  # the closer keeps working
        self.assertEqual(status["ph"], "closed")
        self.assertEqual(reason["ph"], "shift_close")
        self.assertEqual(reason["ca"], "shift_close")
        self.assertEqual(len(self.last_response["sessions_ended"]), 2)
        self.assertNotIn("expected_cash", self.last_response)

    def test_mode_off_touches_nothing(self):
        _, status, _ = self.run_case("false")
        self.assertTrue(all(v is None for v in status.values()), status)
        self.assertEqual(self.last_response["sessions_ended"], [])


if __name__ == "__main__":
    unittest.main()
