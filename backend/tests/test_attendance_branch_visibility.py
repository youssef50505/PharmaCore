"""Branch visibility of GET /api/attendance on the staff (Employees) page.

The shift manager role was merged into pharmacist, but the list gate still compared the
role name with "shift_manager", so no account matched it any more: a pharmacist opening the
Employees page saw only his own attendance rows instead of his branch's. The gate now uses
the view_staff capability (role aliases and per-user overrides included). Cross-branch rows
must never leak, and staff without the capability keep seeing only their own hours.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_attvis_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'attvis.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class AttendanceBranchVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            u = {x.username: x for x in db.query(User).all()}
            # One manual attendance row for a same-branch colleague (assistant, branch 1)
            # and one for another branch's pharmacist (inventory, branch 2).
            db.add_all([
                Attendance(user_id=u["assistant"].id, branch_id=1, work_date=clock.today(), check_in=now, status="present"),
                Attendance(user_id=u["inventory"].id, branch_id=2, work_date=clock.today(), check_in=now, status="present"),
            ])
            db.commit()
            cls.assistant_id = u["assistant"].id
            cls.inventory_id = u["inventory"].id
            cls.pharmacist_id = u["pharmacist"].id
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def visible_ids(self, headers):
        r = self.c.get("/api/attendance", headers=headers)
        self.assertEqual(r.status_code, 200, r.text)
        return {rec["user_id"] for rec in r.json()}

    def test_pharmacist_sees_own_branch_not_other_branches(self):
        h = login(self.c, "pharmacist", "pharma123")
        ids = self.visible_ids(h)
        self.assertIn(self.assistant_id, ids)       # same-branch colleague visible on the staff page
        self.assertNotIn(self.inventory_id, ids)    # never another branch's rows

    def test_deny_override_falls_back_to_own_rows_only(self):
        db = SessionLocal()
        try:
            ph = db.query(User).filter(User.username == "pharmacist").one()
            ph.perm_deny = json.dumps(["view_staff"])
            db.commit()
        finally:
            db.close()
        try:
            h = login(self.c, "pharmacist", "pharma123")
            ids = self.visible_ids(h)
            self.assertEqual(ids, {self.pharmacist_id})
        finally:
            db = SessionLocal()
            try:
                ph = db.query(User).filter(User.username == "pharmacist").one()
                ph.perm_deny = "[]"
                db.commit()
            finally:
                db.close()

    def test_staff_without_view_staff_see_only_their_own_rows(self):
        h = login(self.c, "delivery", "deliver123")
        r = self.c.get("/api/attendance", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(all(rec["user_id"] != self.inventory_id for rec in r.json()))
        self.assertNotIn(self.assistant_id, {rec["user_id"] for rec in r.json()})


if __name__ == "__main__":
    unittest.main()
