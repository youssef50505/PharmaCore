"""Reopen rules for a closed shift: the owner unlocks the drawer, the figures reset, and a busy drawer or
a busy member blocks the reopen. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopen_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopen.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123"), "assistant": ("assistant", "assist123")}


class ShiftReopenTests(unittest.TestCase):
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
        cls.h, cls.uid = {}, {}
        cls.branch = None
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[role] = r.json()["user"]["id"]
            if role == "cashier":
                cls.branch = r.json()["user"]["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def reset(self):
        db = SessionLocal()
        try:
            db.query(ShiftCorrection).delete()
            db.query(ShiftHandover).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(Register).delete()
            db.commit()
        finally:
            db.close()

    def open_shift(self, role="shift_manager", opening=500.0, members=None, register_id=None):
        body = {"branch_id": self.branch, "opening_cash": opening, "member_ids": members or []}
        if register_id:
            body["register_id"] = register_id
        r = self.call(role, "POST", "/api/shifts/open", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def add_drawer(self, name):
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": name})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_reopen_clears_the_close_figures_and_is_audited(self):
        """TC-SH-041: a reopen wipes expected/counted/difference, keeps who and why, and logs a warning."""
        self.reset()
        sid = self.open_shift(opening=500)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        closed = self.call("admin", "GET", "/api/shifts").json()[0]
        self.assertEqual(closed["status"], "closed")
        self.assertEqual(closed["expected_cash"], 500)
        self.assertEqual(closed["difference"], 0)

        db = SessionLocal()
        try:
            last_audit = db.query(AuditLog.id).order_by(AuditLog.id.desc()).first()[0]
        finally:
            db.close()
        r = self.call("admin", "POST", f"/api/shifts/{sid}/reopen", {"reason": "Recount with the owner"})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["status"], "open")
        self.assertFalse(body["locked"])
        self.assertFalse(body["can_reopen"])
        self.assertTrue(body["can_close"])
        self.assertIsNone(body["expected_cash"])
        self.assertIsNone(body["counted_cash"])
        self.assertIsNone(body["difference"])
        self.assertEqual(body["reopen_reason"], "Recount with the owner")
        self.assertIsNotNone(body["reopened_at"])

        db = SessionLocal()
        try:
            rows = db.query(AuditLog).filter(AuditLog.action == "SHIFT_REOPENED", AuditLog.id > last_audit).all()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].severity, "warning")
            # the audit keeps the figures the shift was closed on
            self.assertIn("500", rows[0].details)
            self.assertIn("Recount with the owner", rows[0].details)
            shift = db.query(Shift).filter(Shift.id == sid).first()
            self.assertIsNone(shift.expected_cash)
            self.assertIsNone(shift.closed_at)
            self.assertEqual(shift.reopened_by, self.uid["admin"])
        finally:
            db.close()

    def test_reopen_is_refused_while_another_shift_is_open_on_the_same_drawer(self):
        """TC-SH-042: a closed shift cannot come back to life on a drawer that is in use again."""
        self.reset()
        first = self.open_shift(opening=100)
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{first}/close", {"counted_cash": 100}).status_code, 200)
        second = self.open_shift(opening=50)
        self.assertNotEqual(first, second)
        r = self.call("admin", "POST", f"/api/shifts/{first}/reopen", {"reason": "Late correction"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "shift_already_open")

    def test_reopen_is_refused_when_a_member_is_in_another_open_shift(self):
        """TC-SH-043: a person cannot sit in two open shifts, so a reopen that would do that is refused."""
        self.reset()
        main_drawer = self.add_drawer("Main")
        window_two = self.add_drawer("Window 2")
        first = self.open_shift(opening=100, members=[self.uid["cashier"]], register_id=main_drawer)
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{first}/close", {"counted_cash": 100}).status_code, 200)
        second = self.open_shift(opening=20, members=[self.uid["cashier"]], register_id=window_two)
        self.assertNotEqual(first, second)
        r = self.call("admin", "POST", f"/api/shifts/{first}/reopen", {"reason": "Late correction"})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("another open shift", r.text)

    def test_a_reopened_shift_counts_again_from_what_the_drawer_holds(self):
        """TC-SH-044: after a reopen the drawer is counted again, and the count stated at the reopen is the baseline the
        close is measured against - not the opening cash, which the reopen has already been counted, removed and
        closed on (#2028)."""
        self.reset()
        sid = self.open_shift(opening=500)
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 500}).status_code, 200)
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{sid}/reopen",
                                   {"reason": "Drawer was recounted", "counted_cash": 500}).status_code, 200)
        live = self.call("admin", "GET", "/api/shifts/current").json()["shift"]
        self.assertEqual(live["id"], sid)
        self.assertAlmostEqual(live["figures"]["expected_cash"], 500, places=2)
        # a wrong count after the reopen still needs a reason, and the difference is measured against 500 again
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 470})
        self.assertEqual(r.status_code, 409)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 470, "difference_reason": "Till was short"})
        self.assertEqual(r.status_code, 200, r.text)
        closed = self.call("admin", "GET", "/api/shifts").json()[0]
        self.assertEqual(closed["difference"], -30)
        self.assertEqual(closed["reopen_reason"], "Drawer was recounted")


if __name__ == "__main__":
    unittest.main()
