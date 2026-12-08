"""Shift controls: difference reason, members, overlap, lock/reopen, deactivated accounts."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Branch, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "cashier": ("cashier", "cash123"), "assistant": ("assistant", "assist123")}


class ShiftControlTests(unittest.TestCase):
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
        cls.h, cls.uid = {}, {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[role] = r.json()["user"]["id"]
            cls.branch = r.json()["user"]["branch_id"] if role == "cashier" else getattr(cls, "branch", None)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def reset(self):
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def test_flow(self):
        self.reset()
        # members and responsible person
        r = self.call("shift_manager", "POST", "/api/shifts/open",
                      {"opening_cash": 100, "member_ids": [self.uid["cashier"], self.uid["assistant"]]})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        names = {m["id"]: m["is_responsible"] for m in r.json()["members"]}
        self.assertEqual(len(names), 3)
        self.assertTrue(names[self.uid["shift_manager"]])
        # one open shift per branch
        self.assertEqual(self.call("pharmacist", "POST", "/api/shifts/open", {"opening_cash": 0}).status_code, 400)
        # difference needs a reason (counted 90 vs expected 100), amounts not revealed to the blind closer
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 90})
        self.assertEqual(r.status_code, 409)
        # the blind closer must not see the expected amount; check the message itself,
        # not the whole body (the random request_id hex can contain "100")
        self.assertNotIn("100", r.json()["detail"])
        r = self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 90, "difference_reason": "Gave change wrong"})
        self.assertEqual(r.status_code, 200, r.text)
        owner = self.call("admin", "GET", "/api/shifts").json()[0]
        self.assertEqual(owner["difference"], -10.0)
        self.assertEqual(owner["difference_reason"], "Gave change wrong")
        self.assertTrue(owner["locked"])
        # lock: only the owner reopens, with a reason
        for role in ("shift_manager", "pharmacist", "cashier"):
            self.assertEqual(self.call(role, "POST", f"/api/shifts/{sid}/reopen", {"reason": "need to fix"}).status_code, 403, role)
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{sid}/reopen", {"reason": "x"}).status_code, 422)
        # the person reopening stands at the drawer and says what is left in it: that count is the new baseline, so the
        # same exact count closes it again below (#2028)
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{sid}/reopen",
                                   {"reason": "Counted wrong, recount", "counted_cash": 100}).status_code, 200)
        self.assertEqual(self.call("admin", "POST", f"/api/shifts/{sid}/reopen", {"reason": "Counted wrong again"}).status_code, 400)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(AuditLog).filter(AuditLog.action == "SHIFT_REOPENED").count(), 1)
        finally:
            db.close()
        # exact match closes without a reason
        self.assertEqual(self.call("shift_manager", "POST", f"/api/shifts/{sid}/close", {"counted_cash": 100}).status_code, 200)

    def test_overlap_and_deactivation(self):
        self.reset()
        r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 0, "member_ids": [self.uid["cashier"]]})
        self.assertEqual(r.status_code, 200, r.text)
        # cashier is already in an open shift: an owner cannot put him in a second one (other branch is not needed, same rule)
        db = SessionLocal()
        try:
            other = db.query(Branch).filter(Branch.id != self.branch).first()
            # pretend the open shift is elsewhere and on no drawer, so the drawer rule is not the blocker either
            db.query(Shift).update({"branch_id": other.id, "register_id": None})
            db.commit()
        finally:
            db.close()
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 0, "branch_id": self.branch, "member_ids": [self.uid["cashier"]]})
        self.assertEqual(r.status_code, 400)
        self.assertIn("already in an open shift", r.text)
        self.reset()
        # deactivated staff cannot be added and cannot log in or use an old token
        self.assertEqual(self.call("admin", "PUT", f"/api/users/{self.uid['assistant']}", {"is_active": False}).status_code, 200)
        r = self.call("admin", "POST", "/api/shifts/open", {"opening_cash": 0, "branch_id": self.branch, "member_ids": [self.uid["assistant"]]})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.c.post("/api/auth/login", json={"username": "assistant", "password": "assist123"}).status_code, 403)
        self.assertEqual(self.call("assistant", "GET", "/api/shifts/current").status_code, 401)
        self.assertEqual(self.call("admin", "PUT", f"/api/users/{self.uid['assistant']}", {"is_active": True}).status_code, 200)
        db = SessionLocal()
        try:
            self.assertIsNotNone(db.query(User).filter(User.id == self.uid["assistant"]).first())  # never deleted
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
