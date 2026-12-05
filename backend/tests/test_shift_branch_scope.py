"""Branch scoping on the shift endpoints: a privileged non-owner works only in their own branch.

The owner can hand a single employee the `see_expected_cash` override (staff page). That employee then
passes the guard on the shift summary, so that endpoint must still keep the branch check its siblings have
(`list_shift_corrections`, `close_shift`, `handover_shift`, `shift_cash_out`). Without it the override leaks
another branch's drawer figures. Reopen and corrections are no longer on that list: both are the owner's
alone (#1218 and its follow-up).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sbranch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sbranch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, CashOutRequest, Register, Shift, ShiftCorrection, ShiftHandover, ShiftMember, User,
)
from app.modules.platform.seed import seed_database  # noqa: E402

REASON = "recount needed after a mixed-up coin bag"


class ShiftBranchScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.main_branch_id = db.query(Branch).first().id
            other = Branch(name_en="Second Branch", name_ar="الفرع الثاني", code="SB-2", is_main=False)
            db.add(other)
            db.flush()
            cls.other_branch_id = other.id
            scoped = User(username="scopedmgr", full_name_en="Scoped Manager", full_name_ar="مدير محدود",
                          password_hash=hash_password("scoped123"), role="pharmacist",
                          branch_id=cls.main_branch_id, is_active=True, perm_allow='["see_expected_cash"]')
            db.add(scoped)
            db.add(User(username="ownerb", full_name_en="Branch B Owner", full_name_ar="مالك الفرع الثاني",
                        password_hash=hash_password("ownerb123"), role="admin",
                        branch_id=other.id, is_active=True))
            db.commit()
            cls.scoped_id = scoped.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for key, (user, password) in {"admin": ("admin", "admin123"), "scoped": ("scopedmgr", "scoped123"),
                                      "ownerb": ("ownerb", "ownerb123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": password})
            assert r.status_code == 200, f"login of {user} failed: {r.status_code} {r.text}"
            cls.h[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for model in (CashOutRequest, ShiftCorrection, ShiftHandover, ShiftMember, Shift, Register):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def closed_shift_in_other_branch(self) -> int:
        """The second branch's owner runs a full shift there and closes it."""
        r = self.call("ownerb", "POST", "/api/shifts/open", {"opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        self.assertEqual(r.json()["branch_id"], self.other_branch_id)
        counted = r.json()["figures"]["expected_cash"]
        r = self.call("ownerb", "POST", f"/api/shifts/{shift_id}/close", {"counted_cash": counted})
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    def own_closed_shift(self) -> int:
        r = self.call("scoped", "POST", "/api/shifts/open", {"opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        self.assertEqual(r.json()["branch_id"], self.main_branch_id)
        r = self.call("scoped", "POST", f"/api/shifts/{shift_id}/close",
                      {"counted_cash": 500, "difference_reason": "whatever the drawer shows"})
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    # -- the leak: the override user reaches into the other branch -------------

    def test_summary_of_another_branchs_shift_is_refused(self):
        shift_id = self.closed_shift_in_other_branch()
        r = self.call("scoped", "GET", f"/api/shifts/{shift_id}/summary")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "shift_wrong_branch", r.json())

    def test_correction_on_another_branchs_shift_is_refused(self):
        shift_id = self.closed_shift_in_other_branch()
        r = self.call("scoped", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": -10, "reason": "should not land"})
        self.assertEqual(r.status_code, 403, r.text)
        # corrections are the owner's too now, so the owner-only guard answers before the branch check
        self.assertEqual(r.json()["code"], "shift_owner_only", r.json())
        db = SessionLocal()
        try:
            self.assertEqual(db.query(ShiftCorrection).filter(ShiftCorrection.shift_id == shift_id).count(), 0)
        finally:
            db.close()

    def test_reopen_of_another_branchs_shift_is_refused(self):
        shift_id = self.closed_shift_in_other_branch()
        r = self.call("scoped", "POST", f"/api/shifts/{shift_id}/reopen", {"reason": "should not reopen"})
        self.assertEqual(r.status_code, 403, r.text)
        # the owner-only guard answers first now: the grant no longer reaches a reopen at all (#1218)
        self.assertEqual(r.json()["code"], "shift_owner_only", r.json())
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).first()
            self.assertEqual(shift.status, "closed")
        finally:
            db.close()

    def test_corrections_list_of_another_branchs_shift_was_already_refused(self):
        # list_shift_corrections always had the guard; pin it so the three fixed endpoints match it
        shift_id = self.closed_shift_in_other_branch()
        r = self.call("scoped", "GET", f"/api/shifts/{shift_id}/corrections")
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "shift_wrong_branch", r.json())

    # -- the override still works inside the own branch --------------------------

    def test_override_user_works_normally_in_their_own_branch(self):
        shift_id = self.own_closed_shift()
        r = self.call("scoped", "GET", f"/api/shifts/{shift_id}/summary")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("scoped", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": -10, "reason": "own branch correction"})
        self.assertEqual(r.status_code, 403, f"a correction is the owner's alone, grant or no grant: {r.text}")
        self.assertEqual(r.json()["code"], "shift_owner_only", r.json())
        r = self.call("scoped", "POST", f"/api/shifts/{shift_id}/reopen", {"reason": "recount the drawer fully"})
        self.assertEqual(r.status_code, 403, f"a reopen is the owner's alone, grant or no grant: {r.text}")
        self.assertEqual(r.json()["code"], "shift_owner_only", r.json())

    # -- the owner is never branch-blocked ----------------------------------------

    def test_owner_keeps_full_access_to_the_other_branch(self):
        shift_id = self.closed_shift_in_other_branch()
        r = self.call("admin", "GET", f"/api/shifts/{shift_id}/summary")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/corrections",
                      {"adjustment_amount": 10, "reason": "owner correction anywhere"})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", f"/api/shifts/{shift_id}/reopen", {"reason": "owner reopens anywhere"})
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
