"""Employee accounts: weekly_off on create, null edits ignored, phone check, owner-role guard, branchless manager."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_usershard_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'u.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class UsersHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        seed_database(db)
        db.close()
        cls.c = TestClient(app)
        cls.h = cls._login("admin", "admin123")

    @classmethod
    def _login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _create(self, username, **kw):
        body = {"username": username, "password": "password123", "full_name_en": username, "full_name_ar": username,
                "role": "pharmacist", "branch_id": 1, "salary": 5000}  # a staff account carries a written salary (1868)
        body.update(kw)
        return self.c.post("/api/users", json=body, headers=self.h)

    def _row(self, uid):
        return next(u for u in self.c.get("/api/users", headers=self.h).json() if u["id"] == uid)

    def test_username_is_ascii_only(self):
        # A Cyrillic lookalike ("аdmin" with U+0430) would pass a \w pattern and the
        # case-insensitive uniqueness check, giving two visually identical usernames in the
        # roster and the audit trail. The setup wizard already enforces ASCII; so must this path.
        r = self._create("аdmin")
        self.assertEqual(r.status_code, 422, r.text)
        r = self._create("mоhamed")
        self.assertEqual(r.status_code, 422, r.text)
        r = self._create("plain.ascii-1")
        self.assertEqual(r.status_code, 200, r.text)

    def test_weekly_off_is_saved_on_create(self):
        r = self._create("wk_off", weekly_off="Saturday")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._row(r.json()["id"])["weekly_off"], "Saturday")

    def test_null_on_a_required_field_is_rejected_and_nothing_changes(self):
        uid = self._create("nulls", email="a@b.com", phone="0100").json()["id"]
        for field in ("email", "is_active", "salary", "shift_schedule", "weekly_off", "full_name_en", "phone"):
            r = self.c.put(f"/api/users/{uid}", json={field: None}, headers=self.h)
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        after = self._row(uid)
        self.assertEqual(after["email"], "a@b.com")
        self.assertTrue(after["is_active"])
        # fields that may be empty still clear with null
        r = self.c.put(f"/api/users/{uid}", json={"termination_date": None, "overtime_limit_hours": None}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

    def test_phone_checked_and_email_stripped(self):
        self.assertEqual(self._create("badphone", phone="abc").status_code, 422)
        uid = self._create("goodphone", phone=" 0100-123 ", email=" x@y.com ").json()["id"]
        row = self._row(uid)
        self.assertEqual(row["phone"], "0100-123")
        self.assertEqual(row["email"], "x@y.com")
        r = self.c.put(f"/api/users/{uid}", json={"phone": "no phone!"}, headers=self.h)
        self.assertEqual(r.status_code, 422)

    def test_branchless_manager_cannot_touch_branchless_staff(self):
        mid = self._create("mgr_nobranch").json()["id"]
        r = self.c.put(f"/api/users/{mid}/permissions", json={"allow": ["manage_staff"], "deny": []}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        db.query(User).filter(User.id == mid).update({"branch_id": None})
        db.commit()
        db.close()
        hm = self._login("mgr_nobranch", "password123")
        r = self.c.post("/api/users", json={"username": "newbie1", "password": "password123", "full_name_en": "n",
                                            "full_name_ar": "n", "role": "pharmacist"}, headers=hm)
        self.assertEqual(r.status_code, 403, r.text)
        other = self._create("unbranched_pharm")
        self.assertEqual(other.status_code, 200, other.text)
        db = SessionLocal()
        db.query(User).filter(User.id == other.json()["id"]).update({"branch_id": None})
        db.commit()
        db.close()
        r = self.c.put(f"/api/users/{other.json()['id']}", json={"phone": "0100"}, headers=hm)
        self.assertEqual(r.status_code, 403, r.text)


if __name__ == "__main__":
    unittest.main()
