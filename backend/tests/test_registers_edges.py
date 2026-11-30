"""Cash drawer (register) edges: naming, deactivation, cross-branch access and the "Main" drawer a branch
gets on first use. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_regedges_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'regedges.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123"), "assistant": ("assistant", "assist123")}


class RegisterEdgeTests(unittest.TestCase):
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
        db = SessionLocal()
        try:
            cls.other_branch = db.query(Branch).filter(Branch.id != cls.branch).first().id
        finally:
            db.close()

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

    def registers(self, branch=None):
        r = self.call("admin", "GET", f"/api/registers?branch_id={branch or self.branch}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_branch_with_two_drawers_must_name_the_one_it_opens(self):
        """TC-SH-003: with two drawers open is refused until the drawer is chosen, then it works."""
        self.reset()
        self.registers()  # creates "Main"
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "Window 2"})
        self.assertEqual(r.status_code, 200, r.text)
        second = r.json()["id"]
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"branch_id": self.branch, "opening_cash": 10})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "register_required")
        r = self.call("shift_manager", "POST", "/api/shifts/open",
                      {"branch_id": self.branch, "opening_cash": 10, "register_id": second})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["register_id"], second)
        self.assertEqual(r.json()["register_name"], "Window 2")

    def test_a_drawer_of_another_branch_cannot_take_a_shift(self):
        """TC-SH-004: naming a drawer that belongs to a different branch is a 404, not a silent fallback."""
        self.reset()
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.other_branch, "name": "Main"})
        self.assertEqual(r.status_code, 200, r.text)
        foreign = r.json()["id"]
        r = self.call("shift_manager", "POST", "/api/shifts/open",
                      {"branch_id": self.branch, "opening_cash": 10, "register_id": foreign})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["code"], "register_not_found")

    def test_a_deactivated_drawer_refuses_a_shift(self):
        """TC-SH-005: a drawer that was switched off cannot take money (no API deactivates one yet, so the flag is set directly)."""
        self.reset()
        self.registers()
        db = SessionLocal()
        try:
            reg = db.query(Register).filter(Register.branch_id == self.branch).first()
            reg.is_active = False
            reg_id = reg.id
            db.commit()
        finally:
            db.close()
        r = self.call("shift_manager", "POST", "/api/shifts/open",
                      {"branch_id": self.branch, "opening_cash": 10, "register_id": reg_id})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "register_inactive")
        # and the drawer list still shows it, flagged inactive, so the owner can see what was switched off
        listed = {row["id"]: row for row in self.registers()}
        self.assertFalse(listed[reg_id]["is_active"])

    def test_a_drawer_needs_a_real_name_and_the_name_is_capped(self):
        """TC-SH-006: blank names are refused, a name over 60 characters is refused, and case-only duplicates are refused."""
        self.reset()
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "   "})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "register_name_required")
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "x" * 61})
        self.assertEqual(r.status_code, 422, r.text)
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "x" * 60})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["name"]), 60)
        self.assertEqual(self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "x" * 60}).status_code, 409)
        # a name that only differs in case is the same drawer to the person reading the list, so it is refused
        self.assertEqual(self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "Main"}).status_code, 200)
        r = self.call("admin", "POST", "/api/registers", {"branch_id": self.branch, "name": "MAIN"})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "register_name_taken")

    def test_the_drawer_list_creates_main_and_shows_the_open_shift(self):
        """TC-SH-001/002: a branch that never added a drawer gets "Main", and the list carries the open shift per drawer."""
        self.reset()
        rows = self.registers()
        self.assertEqual([row["name"] for row in rows], ["Main"])
        self.assertIsNone(rows[0]["open_shift_id"])
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"branch_id": self.branch, "opening_cash": 25})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.registers()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["open_shift_id"], r.json()["id"])
        # the other branch has its own drawer and none of this one's shifts
        other = self.registers(branch=self.other_branch)
        self.assertTrue(all(row["branch_id"] == self.other_branch for row in other))
        self.assertTrue(all(row["open_shift_id"] is None for row in other))

    def test_only_the_owner_adds_a_drawer(self):
        """TC-SH-007: every other role is refused, and the refusal is a stable code."""
        self.reset()
        for role in ("shift_manager", "pharmacist", "cashier", "assistant"):
            r = self.call(role, "POST", "/api/registers", {"branch_id": self.branch, "name": f"Drawer {role}"})
            self.assertEqual(r.status_code, 403, f"{role}: {r.text}")
            self.assertEqual(r.json()["code"], "register_forbidden", role)


if __name__ == "__main__":
    unittest.main()
