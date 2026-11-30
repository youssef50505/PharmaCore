"""Shift corrections contract: a correction must change something, and a double submit must not double the books.

Corrections adjust how the books explain a closed shift, so:
  * an adjustment that rounds to 0.00 is refused (`amount_too_small`), like every other money input;
  * the same owner sending the identical correction again within the dedupe window (double click, retry
    after a dropped connection) gets the first correction back, exactly like the cash-out double-submit
    guard - a second row would double the reported `net_adjustment`.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sccontract_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sccontract.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, CashOutRequest, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

REASON = "coins found behind the drawer the next morning"


class ShiftCorrectionContractTests(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, f"login failed: {r.status_code} {r.text}"
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for model in (CashOutRequest, ShiftCorrection, ShiftHandover, ShiftMember, Shift, Register):
                db.query(model).delete()
            db.query(AuditLog).filter(AuditLog.action == "SHIFT_CORRECTION_ADDED").delete()
            db.commit()
        finally:
            db.close()

    def call(self, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h)

    def closed_shift(self) -> int:
        r = self.call("POST", "/api/shifts/open", {"opening_cash": 1000})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        counted = r.json()["figures"]["expected_cash"]
        r = self.call("POST", f"/api/shifts/{shift_id}/close", {"counted_cash": counted})
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    def correction_rows(self, shift_id):
        db = SessionLocal()
        try:
            return db.query(ShiftCorrection).filter(ShiftCorrection.shift_id == shift_id).all()
        finally:
            db.close()

    def test_zero_adjustment_is_refused(self):
        shift_id = self.closed_shift()
        r = self.call("POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": 0, "reason": "nothing actually changed"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "amount_too_small", r.json())
        self.assertEqual(self.correction_rows(shift_id), [])

    def test_adjustment_that_rounds_to_zero_is_refused(self):
        shift_id = self.closed_shift()
        r = self.call("POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": 0.004, "reason": "a fraction of a piaster"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "amount_too_small", r.json())
        self.assertEqual(self.correction_rows(shift_id), [])

    def test_negative_adjustment_is_fine(self):
        shift_id = self.closed_shift()
        r = self.call("POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": -0.01, "reason": "one piaster over, removed"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_double_submit_returns_the_first_correction(self):
        shift_id = self.closed_shift()
        body = {"correction_type": "drawer_short", "adjustment_amount": -25.5, "reason": REASON}
        r1 = self.call("POST", f"/api/shifts/{shift_id}/corrections", body)
        self.assertEqual(r1.status_code, 200, r1.text)
        r2 = self.call("POST", f"/api/shifts/{shift_id}/corrections", body)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r1.json()["id"], r2.json()["id"], "a double submit replays the first correction")
        rows = self.correction_rows(shift_id)
        self.assertEqual(len(rows), 1, "the books get one correction, not two")
        db = SessionLocal()
        try:
            audits = db.query(AuditLog).filter(AuditLog.action == "SHIFT_CORRECTION_ADDED",
                                               AuditLog.entity_id == str(shift_id)).all()
            self.assertEqual(len(audits), 1)
        finally:
            db.close()

    def test_a_real_second_correction_is_not_swallowed(self):
        shift_id = self.closed_shift()
        r1 = self.call("POST", f"/api/shifts/{shift_id}/corrections",
                       {"adjustment_amount": -25.5, "reason": REASON})
        r2 = self.call("POST", f"/api/shifts/{shift_id}/corrections",
                       {"adjustment_amount": 40, "reason": "and the change fund came back short"})
        self.assertEqual(r1.status_code, 200, r1.text)
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertNotEqual(r1.json()["id"], r2.json()["id"])
        self.assertEqual(len(self.correction_rows(shift_id)), 2)


if __name__ == "__main__":
    unittest.main()
