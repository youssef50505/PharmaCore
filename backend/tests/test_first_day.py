"""First-day checklist endpoint: each step flips when the thing is done, owner-only, read-only."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_fd_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fd.db').as_posix()}"
TEST_BACKUP_DIR = TMP / "backups"  # conftest points BACKUP_DIR here, so earlier modules' backups never count
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402


def login(c, u, p):
    sec.clear_failed_logins(f"login:{u}")
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def steps(c, h):
    r = c.get("/api/admin/first-day", headers=h)
    assert r.status_code == 200, r.text
    return {s["key"]: s for s in r.json()["steps"]}, r.json()


class FirstDayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        b = Branch(name_en="Main", name_ar="الرئيسي", code="B1", is_main=True)
        db.add(b)
        db.flush()
        db.add(User(username="owner", full_name_en="O", full_name_ar="م", password_hash=hash_password("admin123"), role="admin", branch_id=b.id))
        db.commit()
        db.close()
        cls.c = TestClient(app)

    def test_1_steps_flip_one_by_one(self):
        h = login(self.c, "owner", "admin123")
        with mock.patch.dict(os.environ, {"PHARMACORE_SECRET_KEY": ""}):
            s, body = steps(self.c, h)
            self.assertEqual(s["owner_password"]["status"], "FAIL")
            self.assertIn("owner", s["owner_password"]["fix_en"])
            self.assertEqual(s["secret_key"]["status"], "FAIL")
            self.assertEqual(s["backup_made"]["status"], "FAIL")
            self.assertEqual(s["restore_tested"]["status"], "FAIL")
            self.assertEqual(s["branches"]["status"], "PASS")
            self.assertEqual(s["staff"]["status"], "FAIL")
            self.assertEqual(s["staff"]["page"], "employees")
            self.assertFalse(body["all_done"])
            self.assertEqual((body["done"], body["total"]), (1, 7))
        with mock.patch.dict(os.environ, {"PHARMACORE_SECRET_KEY": "k" * 40}):
            self.assertEqual(steps(self.c, h)[0]["secret_key"]["status"], "PASS")
        # change the password through the real endpoint, make a backup, dry-run it, add staff
        r = self.c.post("/api/auth/change-password", headers=h, json={"current_password": "admin123", "new_password": "Owner-new-pass-2026"})
        self.assertEqual(r.status_code, 200, r.text)
        h = login(self.c, "owner", "Owner-new-pass-2026")
        r = self.c.post("/api/security/backup", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        name = self.c.get("/api/security/backups", headers=h).json()[0]["filename"]
        self.assertEqual(self.c.post(f"/api/security/restore/{name}/dry-run", headers=h).status_code, 200)
        db = SessionLocal()
        b = db.query(Branch).first()
        db.add(User(username="sara", full_name_en="S", full_name_ar="س", password_hash=hash_password("Staff-pass-2026"), role="pharmacist", branch_id=b.id))
        db.commit()
        db.close()
        with mock.patch.dict(os.environ, {"PHARMACORE_SECRET_KEY": "k" * 40}):
            s, body = steps(self.c, h)
            self.assertEqual(s["opening_balances"]["status"], "FAIL")  # the only step left
            self.assertEqual(s["opening_balances"]["page"], "finance")
            self.assertEqual((body["done"], body["total"]), (6, 7))
            self.assertEqual(self.c.put("/api/ledger/opening-balances", headers=h, json={"as_of": "2026-12-01", "cash": 500}).status_code, 200)
            s, body = steps(self.c, h)
        self.assertTrue(body["all_done"], {k: v["status"] for k, v in s.items()})
        self.assertTrue(all(v["fix_en"] == "" and v["page"] is None for v in s.values()))

    def test_2_owner_only(self):
        self.assertEqual(self.c.get("/api/admin/first-day").status_code, 401)
        h = login(self.c, "sara", "Staff-pass-2026")
        self.assertEqual(self.c.get("/api/admin/first-day", headers=h).status_code, 403)


if __name__ == "__main__":
    unittest.main()
