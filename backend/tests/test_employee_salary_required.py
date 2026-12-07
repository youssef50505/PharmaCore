"""A staff account is created with the salary the owner wrote, or not at all.

The employee form used to open with 10000 already in the salary box, so an account created in a hurry carried a real
wage nobody decided on, and that wage reaches the payroll and the financial screens. The form no longer fills the box
and the API refuses a staff account the owner creates without a salary: no default, and nothing invented on the way in.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salary_req_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'salary.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

STAFF = {"password": "pw12345678", "full_name_en": "Cash Seventy Seven",
         "full_name_ar": "كاشير سبعة وسبعين", "role": "assistant", "branch_id": 1}


def staff(username, **extra):
    """A fresh username per test: these tests share one database, and a taken name would fail for the wrong reason."""
    return dict(STAFF, username=username, **extra)


class EmployeeSalaryRequired(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_staff_account_without_a_salary_is_refused(self):
        r = self.c.post("/api/users", headers=self.h, json=staff("cash77"))
        self.assertEqual(r.status_code, 400, r.text[:300])
        self.assertIn("salary", r.text.lower())
        db = SessionLocal()
        try:
            self.assertIsNone(db.query(User).filter(User.username == "cash77").first(),
                              "the account was created anyway")
        finally:
            db.close()

    def test_the_salary_the_owner_writes_is_the_salary_stored(self):
        r = self.c.post("/api/users", headers=self.h, json=staff("cash79", salary=4250))
        self.assertEqual(r.status_code, 200, r.text[:300])
        db = SessionLocal()
        try:
            self.assertEqual(float(db.query(User).filter(User.username == "cash79").first().salary), 4250.0)
        finally:
            db.close()

    def test_an_owner_account_may_have_no_salary(self):
        """The owner draws from the business, he is not paid a wage: an admin account without a salary is a real case and
        the guard must not stand in its way."""
        r = self.c.post("/api/users", headers=self.h, json=staff("boss2", role="admin", branch_id=None))
        self.assertEqual(r.status_code, 200, r.text[:300])
        db = SessionLocal()
        try:
            self.assertEqual(float(db.query(User).filter(User.username == "boss2").first().salary), 0.0)
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()
