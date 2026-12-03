"""GET /api/attendance/daily (the Hours page): the owner's own account must see the whole team.

`_visible_users` compared the role name with "admin" literally. The owner account under its older name
("owner") aliases to admin for every require_roles guard, but it did not match that literal and did not
match "shift_manager" either, so it fell through to the last branch and saw only its own hours while an
admin-role account saw everyone. Hours feed payroll, so a silently truncated view is the expensive kind.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_hours_owner_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'hoursowner.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Attendance, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class HoursOwnerVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            users = {x.username: x for x in db.query(User).all()}
            db.add(User(username="owneracct", full_name_en="Owner Account", full_name_ar="Owner Account",
                        password_hash=hash_password("owner12345678"), role="owner", branch_id=1, is_active=True))
            db.add(Attendance(user_id=users["assistant"].id, branch_id=1, work_date=clock.today(), check_in=now,
                              status="present"))
            db.commit()
            cls.assistant_id = users["assistant"].id
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def totals_ids(self, headers):
        r = self.c.get("/api/attendance/daily", headers=headers)
        self.assertEqual(200, r.status_code, r.text)
        return {row["user_id"] for row in r.json()["totals"]}

    def test_an_admin_account_sees_the_whole_team(self):
        self.assertIn(self.assistant_id, self.totals_ids(login(self.c, "admin", "admin123")))

    def test_an_owner_role_account_sees_the_whole_team_too(self):
        ids = self.totals_ids(login(self.c, "owneracct", "owner12345678"))
        self.assertIn(self.assistant_id, ids)

    def test_an_assistant_still_sees_only_itself(self):
        ids = self.totals_ids(login(self.c, "assistant", "assist123"))
        self.assertEqual(1, len(ids), ids)


if __name__ == "__main__":
    unittest.main()
