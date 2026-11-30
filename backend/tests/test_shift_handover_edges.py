"""Handover edges: who may take the drawer, who may give it, and what the person taking it over can see.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_handedges_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'handedges.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123"), "assistant": ("assistant", "assist123")}


class HandoverEdgeTests(unittest.TestCase):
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

    def open_shift(self, role="shift_manager", opening=300.0, members=None, register_id=None):
        body = {"branch_id": self.branch, "opening_cash": opening, "member_ids": members or []}
        if register_id:
            body["register_id"] = register_id
        r = self.call(role, "POST", "/api/shifts/open", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_the_owner_can_hand_over_a_drawer_they_are_not_responsible_for(self):
        """TC-SH-031: the owner is not a member of the shift but still hands the drawer on, and the log names the owner."""
        self.reset()
        sid = self.open_shift(opening=300)
        r = self.call("admin", "POST", f"/api/shifts/{sid}/handover",
                      {"to_user_id": self.uid["cashier"], "counted_cash": 300})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["responsible"]["en"], self.call("cashier", "GET", "/api/shifts/current").json()["shift"]["responsible"]["en"])
        db = SessionLocal()
        try:
            row = db.query(ShiftHandover).filter(ShiftHandover.shift_id == sid).first()
            self.assertEqual(row.from_user_id, self.uid["admin"])
            self.assertEqual(row.to_user_id, self.uid["cashier"])
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "SHIFT_HANDOVER").count(), 1)
        finally:
            db.close()

    def test_unknown_or_deactivated_people_cannot_take_the_drawer(self):
        """TC-SH-032: a missing id and a switched-off account both answer with the same staff_not_found code."""
        self.reset()
        sid = self.open_shift(opening=100)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover", {"to_user_id": 999999, "counted_cash": 100})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "staff_not_found")
        db = SessionLocal()
        try:
            db.query(User).filter(User.id == self.uid["assistant"]).update({"is_active": False})
            db.commit()
        finally:
            db.close()
        try:
            r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover",
                          {"to_user_id": self.uid["assistant"], "counted_cash": 100})
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "staff_not_found")
        finally:
            db = SessionLocal()
            try:
                db.query(User).filter(User.id == self.uid["assistant"]).update({"is_active": True})
                db.commit()
            finally:
                db.close()

    def test_a_person_in_another_open_shift_cannot_take_the_drawer(self):
        """TC-SH-033: a cashier working another drawer cannot hold two drawers at once."""
        self.reset()
        first = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "Main"}).json()["id"]
        second = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "Window 2"}).json()["id"]
        sid = self.open_shift(opening=100, register_id=first)
        other = self.open_shift(role="pharmacist", opening=50, members=[self.uid["assistant"]], register_id=second)
        self.assertNotEqual(sid, other)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover",
                      {"to_user_id": self.uid["assistant"], "counted_cash": 100})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "staff_in_open_shift")

    def test_a_person_denied_the_close_permission_cannot_take_the_drawer(self):
        """TC-SH-034: the drawer follows the close permission, so an override that denies it blocks the handover."""
        self.reset()
        sid = self.open_shift(opening=100)
        r = self.call("admin", "PUT", f"/api/users/{self.uid['cashier']}/permissions", {"allow": [], "deny": ["close_shift"]})
        self.assertEqual(r.status_code, 200, r.text)
        try:
            r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover",
                          {"to_user_id": self.uid["cashier"], "counted_cash": 100})
            self.assertEqual(r.status_code, 400, r.text)
            self.assertEqual(r.json()["code"], "staff_cannot_hold_drawer")
        finally:
            self.call("admin", "PUT", f"/api/users/{self.uid['cashier']}/permissions", {"allow": [], "deny": []})

    def test_the_person_taking_over_joins_the_members_and_counts_blind(self):
        """TC-SH-035: the new holder becomes a member, sees who holds the drawer, and never sees the expected amount."""
        self.reset()
        sid = self.open_shift(opening=100)
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/handover",
                      {"to_user_id": self.uid["pharmacist"], "counted_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertNotIn("expected_cash", body)
        self.assertNotIn("difference", body)
        self.assertEqual(body["handed_over_to"], self.call("pharmacist", "GET", "/api/shifts/current").json()["shift"]["responsible"])
        self.assertIn(self.uid["pharmacist"], [m["id"] for m in self.call("admin", "GET", "/api/shifts").json()[0]["members"]])
        live = self.call("pharmacist", "GET", "/api/shifts/current").json()["shift"]
        self.assertEqual(live["id"], sid)
        self.assertNotIn("expected_cash", live)
        self.assertNotIn("opening_cash", live)
        self.assertEqual(len(live["handovers"]), 1)
        self.assertNotIn("counted_cash", live["handovers"][0])
        # the person now holding it can hand it on; the shift stays open and nothing was closed
        self.assertEqual(live["status"], "open")
        self.assertEqual(self.call("pharmacist", "POST", f"/api/shifts/{sid}/handover",
                                   {"to_user_id": self.uid["cashier"], "counted_cash": 100}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
