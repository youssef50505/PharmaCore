"""Shift corrections: the owner explains a closed shift's cash with an additive line, without reopening it."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_scorr_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'scorr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Shift, ShiftCorrection, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {
    "admin": ("admin", "admin123"),
    "shift_manager": ("shift", "shift123"),
    "pharmacist": ("pharmacist", "pharma123"),
    "cashier": ("cashier", "cash123"),
}
REASON = "Bag of coins fell behind the drawer, found the next morning"


class ShiftCorrectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftCorrection).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (user, password) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, f"login of {user} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def open_shift(self):
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 1000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def closed_shift(self):
        shift_id = self.open_shift()
        r = self.call("shift_manager", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": 1000})
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    def test_owner_records_a_correction_and_the_shift_figures_stay_untouched(self):
        shift_id = self.closed_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"correction_type": "drawer_short", "adjustment_amount": -25.5, "reason": REASON})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["shift_id"], shift_id)
        self.assertEqual(body["correction_type"], "drawer_short")
        self.assertEqual(body["adjustment_amount"], -25.5)
        self.assertEqual(body["reason"], REASON)
        self.assertTrue(body["created_by"])

        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).first()
            self.assertEqual(float(shift.counted_cash), 1000.0)
            self.assertEqual(float(shift.difference), 0.0)
            self.assertFalse(shift.reopened_at, "a correction must not reopen the shift")
            audits = db.query(AuditLog).filter(AuditLog.action == "SHIFT_CORRECTION_ADDED",
                                               AuditLog.entity_id == str(shift_id)).all()
            self.assertEqual(len(audits), 1)
            self.assertIn("-25.50", audits[0].details)
            self.assertIn(REASON, audits[0].details)
            self.assertEqual(audits[0].severity, "warning")
        finally:
            db.close()

        listing = self.call("admin", "GET", f"/api/shifts/{shift_id}/corrections")
        self.assertEqual(listing.status_code, 200, listing.text)
        data = listing.json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["net_adjustment"], -25.5)
        self.assertEqual(data["status"], "closed")

    def test_corrections_add_up_on_the_same_shift(self):
        shift_id = self.closed_shift()
        for amount in (-10, -5.25):
            r = self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                          {"adjustment_amount": amount, "reason": REASON})
            self.assertEqual(r.status_code, 200, r.text)
        data = self.call("admin", "GET", f"/api/shifts/{shift_id}/corrections").json()
        self.assertEqual(data["count"], 2)
        self.assertEqual(data["net_adjustment"], -15.25)

    def test_only_the_owner_can_record_a_correction(self):
        shift_id = self.closed_shift()
        for role in ("shift_manager", "pharmacist", "cashier"):
            r = self.call(role, "POST", f"/api/shifts/{shift_id}/corrections",
                          {"adjustment_amount": -5, "reason": REASON})
            self.assertEqual(r.status_code, 403, f"{role} was allowed: {r.text}")

    def test_an_open_shift_has_no_corrections(self):
        shift_id = self.open_shift()
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": -5, "reason": REASON})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("closed", r.json()["detail"].lower())
        self.call("shift_manager", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": 1000})

    def test_reason_and_type_are_validated(self):
        shift_id = self.closed_shift()
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                                   {"adjustment_amount": -5, "reason": "x"}).status_code, 422)
        bad_type = self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                             {"correction_type": "free_money", "adjustment_amount": -5, "reason": REASON})
        self.assertEqual(bad_type.status_code, 400, bad_type.text)
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                                   {"adjustment_amount": 2_000_000, "reason": REASON}).status_code, 422)

    def test_reading_corrections_follows_shift_figure_access(self):
        shift_id = self.closed_shift()
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                                   {"adjustment_amount": -5, "reason": REASON}).status_code, 200)
        self.assertEqual(self.call("pharmacist", "GET", f"/api/shifts/{shift_id}/corrections").status_code, 200)
        self.assertEqual(self.call("cashier", "GET", f"/api/shifts/{shift_id}/corrections").status_code, 403)

    def test_unknown_shift_is_404(self):
        self.assertEqual(self.call("admin", "GET", "/api/shifts/999999/corrections").status_code, 404)
        self.assertEqual(self.call("admin", "POST", "/api/shifts/999999/corrections",
                                   {"adjustment_amount": -5, "reason": REASON}).status_code, 404)


if __name__ == "__main__":
    unittest.main()
