"""Who sees and who does what on the shifts page, as one table: every role against every shift endpoint.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shiftmatrix_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'matrix.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123"),
          "assistant": ("assistant", "assist123"), "cashier": ("cashier", "cash123"), "delivery": ("delivery", "deliver123")}

ROLES = list(LOGINS)
OWNER = "admin"
SEES_FIGURES = {"admin", "shift_manager", "pharmacist"}      # can_see_shift_figures
MANAGES_DRAWER = {"admin", "shift_manager", "pharmacist"}    # can_manage_drawer


class ShiftPermissionMatrixTests(unittest.TestCase):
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

    def open_shift(self):
        r = self.call("shift_manager", "POST", "/api/shifts/open",
                      {"branch_id": self.branch, "opening_cash": 200, "member_ids": [self.uid["cashier"]]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def test_current_shift_hides_the_expected_cash_from_everyone_but_the_owner(self):
        """TC-SH-051: the open shift card: everybody reads it, only the owner gets the expected amount."""
        self.reset()
        self.open_shift()
        for role in ROLES:
            with self.subTest(role=role):
                r = self.call(role, "GET", "/api/shifts/current")
                self.assertEqual(r.status_code, 200, r.text)
                body = r.json()
                self.assertIsNotNone(body["shift"])
                self.assertEqual(body["shift"]["id"], body["shift"]["id"])
                self.assertEqual("expected_cash" in body["shift"], role == OWNER, role)
                self.assertEqual("figures" in body["shift"], role in SEES_FIGURES, role)
                self.assertEqual("by_person" in body["shift"], role == OWNER, role)
                # the drawer payments list is on the card for every role that can close a shift (all but delivery):
                # the person counting the drawer sees what left it, the amounts of a cash-out are not hidden
                self.assertEqual("cash_outs" in body["shift"], role != "delivery", role)

    def test_drawer_payments_need_the_manage_drawer_permission(self):
        """TC-SH-052: a cash-out is refused to the selling roles and to delivery with a stable code.

        This used to expect 200 for every drawer-capable role on a drawer the shift manager opened, which pinned the
        hole D102 describes: the person the count is refused for could empty the till first. A drawer-capable role that
        does not hold this drawer is now refused with `shift_not_your_drawer`; the opener and the owner are not."""
        self.reset()
        sid = self.open_shift()  # opened by shift_manager, with the cashier as a member
        for role in ROLES:
            with self.subTest(role=role):
                r = self.call(role, "POST", f"/api/shifts/{sid}/cash-out",
                              {"category": "supplies", "description": f"bags {role}", "amount": 5})
                if role in ("shift_manager", OWNER):
                    self.assertEqual(r.status_code, 200, r.text)
                elif role in MANAGES_DRAWER:
                    self.assertEqual(r.status_code, 403, r.text)
                    self.assertEqual(r.json()["code"], "shift_not_your_drawer",
                                     "a drawer-capable role that does not hold this drawer is refused by the drawer rule")
                else:
                    self.assertEqual(r.status_code, 403, r.text)
                    self.assertEqual(r.json()["code"], "drawer_forbidden")

    def test_the_shift_summary_is_redacted_for_staff(self):
        """TC-SH-053: the printable summary answers shift_not_closed on an open shift to the roles that see shift
        figures and 403 to everybody else; on a closed shift the staff copy never carries the owner-only money rows."""
        self.reset()
        sid = self.open_shift()
        for role in ROLES:
            with self.subTest(role=role):
                r = self.call(role, "GET", f"/api/shifts/{sid}/summary")
                if role in SEES_FIGURES:
                    self.assertEqual(r.json()["code"], "shift_not_closed", role)
                else:
                    self.assertEqual(r.status_code, 403, r.text)
                    self.assertEqual(r.json()["code"], "shift_owner_only")
        expected = self.call("admin", "GET", "/api/shifts/current").json()["shift"]["figures"]["expected_cash"]
        r = self.call("admin", "POST", f"/api/shifts/{sid}/close",
                      {"counted_cash": expected, "close_reason": "the owner counted the till"})
        self.assertEqual(r.status_code, 200, r.text)
        for role in ROLES:
            with self.subTest(role=role):
                r = self.call(role, "GET", f"/api/shifts/{sid}/summary")
                if role not in SEES_FIGURES:
                    self.assertEqual(r.status_code, 403, r.text)
                    self.assertEqual(r.json()["code"], "shift_owner_only")
                    continue
                self.assertEqual(r.status_code, 200, r.text)
                slip = r.json()
                for key in ("sales_total", "by_method", "counted_cash", "returns_total", "top_items"):
                    self.assertIn(key, slip, f"{role}: {key}")
                if role == OWNER:
                    for key in ("expected_cash", "difference", "by_person", "opening_cash"):
                        self.assertIn(key, slip, f"owner: {key}")
                else:
                    for key in ("expected_cash", "difference", "by_person", "opening_cash",
                                "cash_sales", "cash_refunds", "cash_out_requests"):
                        self.assertNotIn(key, slip, f"{role} must not see {key}")

    def test_corrections_follow_the_shift_figures_permission(self):
        """TC-SH-054: reading corrections is open to the roles that see shift figures; writing them is the owner's."""
        self.reset()
        sid = self.open_shift()
        for role in ROLES:
            with self.subTest(role=role):
                r = self.call(role, "GET", f"/api/shifts/{sid}/corrections")
                self.assertEqual(r.status_code, 200 if role in SEES_FIGURES else 403, r.text)
                w = self.call(role, "POST", f"/api/shifts/{sid}/corrections",
                              {"correction_type": "cash_adjustment", "adjustment_amount": 1, "reason": "matrix check"})
                self.assertEqual(w.status_code, 403 if role != OWNER else 400, f"{role}: {w.text}")

    def test_only_the_owner_adds_a_drawer(self):
        """TC-SH-055: adding a drawer is the owner's; every other role gets register_forbidden."""
        self.reset()
        for role in ROLES:
            with self.subTest(role=role):
                r = self.call(role, "POST", "/api/registers", {"branch_id": self.branch, "name": f"Drawer {role}"})
                self.assertEqual(r.status_code, 200 if role == OWNER else 403, r.text)

    def test_every_role_that_works_a_shift_can_open_one(self):
        """TC-SH-056: close_shift defaults to every drawer-working role, so five of the six can open a shift.

        The delivery role has no shifts page and no drawer: it gets 403 shift_open_forbidden (#383).
        """
        for role in ROLES:
            self.reset()
            with self.subTest(role=role):
                r = self.call(role, "POST", "/api/shifts/open", {"branch_id": self.branch, "opening_cash": 0})
                if role == "delivery":
                    self.assertEqual(r.status_code, 403, f"{role}: {r.text}")
                    self.assertEqual(r.json()["code"], "shift_open_forbidden", role)
                else:
                    self.assertEqual(r.status_code, 200, f"{role}: {r.text}")
                    self.assertEqual(r.json()["status"], "open", role)


if __name__ == "__main__":
    unittest.main()
