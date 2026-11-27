"""Drawer cash-outs above the owner's threshold wait for approval and do not touch expected cash until approved."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_coa_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'coa.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, CashOutRequest, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123")}


class CashOutApprovalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def expected(self, sid):
        return self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]["expected_cash"]

    def test_threshold_pending_approve_reject(self):
        self.assertEqual(self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "-5"}}).status_code, 422)
        self.assertEqual(self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "200"}}).status_code, 200)
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 1000}).json()["id"]
        base = f"/api/shifts/{sid}/cash-out"

        small = self.call("shift_manager", "POST", base, {"category": "supplies", "description": "Bags and tape", "amount": 150})
        self.assertEqual(small.status_code, 200, small.text)
        self.assertFalse(small.json().get("pending"))
        self.assertAlmostEqual(self.expected(sid), 850, places=2)

        big = self.call("shift_manager", "POST", base, {"category": "maintenance", "description": "AC repair", "amount": 500, "reference_no": "R-1"})
        self.assertEqual(big.status_code, 200, big.text)
        self.assertTrue(big.json()["pending"])
        rid = big.json()["request_id"]
        self.assertAlmostEqual(self.expected(sid), 850, places=2)  # pending does not move expected cash

        # the owner sees it and the requester sees their own, another person does not
        reqs = self.call("admin", "GET", f"/api/shifts/{sid}/cash-out-requests").json()
        self.assertEqual([r["id"] for r in reqs], [rid])
        self.assertEqual(len(self.call("shift_manager", "GET", f"/api/shifts/{sid}/cash-out-requests").json()), 1)
        self.assertEqual(self.call("pharmacist", "GET", f"/api/shifts/{sid}/cash-out-requests").json(), [])
        # only the owner decides
        self.assertEqual(self.call("shift_manager", "POST", f"/api/cash-out-requests/{rid}/approve").status_code, 403)
        ok = self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve")
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertAlmostEqual(self.expected(sid), 350, places=2)
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{rid}/approve").status_code, 400)  # not twice
        self.assertAlmostEqual(self.expected(sid), 350, places=2)

        # reject needs a reason and changes nothing
        r2 = self.call("shift_manager", "POST", base, {"category": "other", "description": "Big thing", "amount": 300}).json()["request_id"]
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{r2}/reject", {"note": ""}).status_code, 422)
        self.assertEqual(self.call("admin", "POST", f"/api/cash-out-requests/{r2}/reject", {"note": "No receipt"}).status_code, 200)
        self.assertAlmostEqual(self.expected(sid), 350, places=2)

        # the owner is never held back; a requester can cancel their own pending one
        own = self.call("admin", "POST", base, {"category": "other", "description": "Owner paid", "amount": 400})
        self.assertFalse(own.json().get("pending"))
        r3 = self.call("shift_manager", "POST", base, {"category": "other", "description": "Cancel me", "amount": 250}).json()["request_id"]
        self.assertEqual(self.call("pharmacist", "DELETE", f"/api/cash-out-requests/{r3}").status_code, 403)
        self.assertEqual(self.call("shift_manager", "DELETE", f"/api/cash-out-requests/{r3}").status_code, 200)

        # a pending one is dropped when the shift closes and the close still counts blind
        self.call("shift_manager", "POST", base, {"category": "other", "description": "Left pending", "amount": 260})
        close = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 0, "difference_reason": "count"})
        self.assertEqual(close.status_code, 200, close.text)
        db = SessionLocal()
        try:
            acts = {a.action for a in db.query(AuditLog).all()}
        finally:
            db.close()
        for a in ("SHIFT_CASH_OUT_REQUESTED", "SHIFT_CASH_OUT_APPROVED", "SHIFT_CASH_OUT_REJECTED", "SHIFT_CASH_OUT_REQUEST_CANCELLED", "SHIFT_CASH_OUT_REQUEST_EXPIRED"):
            self.assertIn(a, acts)

    def test_threshold_zero_is_off(self):
        self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": "0"}})
        db = SessionLocal()
        try:
            db.query(CashOutRequest).delete(); db.query(ShiftMember).delete(); db.query(Shift).delete(); db.commit()
        finally:
            db.close()
        sid = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 5000}).json()["id"]
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/cash-out", {"category": "other", "description": "Large but allowed", "amount": 3000})
        self.assertFalse(r.json().get("pending"))
        self.assertAlmostEqual(self.expected(sid), 2000, places=2)


if __name__ == "__main__":
    unittest.main()
