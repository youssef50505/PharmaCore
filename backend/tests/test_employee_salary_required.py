"""A new employee account is refused until the owner states its salary (#1868).

The form on the employees page opened holding 10000, so an account nobody had priced was created
with a salary the owner never typed, and the payroll run then paid it. The form now opens empty;
this is the other wall: an owner's create call that carries no salary at all is refused, and zero
stays a legal answer for an unpaid account because it is a number the owner typed on purpose.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_salreq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class EmployeeSalaryRequiredTests(unittest.TestCase):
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
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def body(self, name, **extra):
        base = {"username": name, "password": "longenough1", "full_name_en": "X", "full_name_ar": "س",
                "role": "pharmacist", "branch_id": 1}
        base.update(extra)
        return base

    def _count(self, name):
        db = SessionLocal()
        try:
            return db.query(User).filter(User.username == name).count()
        finally:
            db.close()

    def _salary(self, name):
        db = SessionLocal()
        try:
            return db.query(User.salary).filter(User.username == name).first()[0]
        finally:
            db.close()

    def test_a_new_employee_without_a_stated_salary_is_refused(self):
        r = self.c.post("/api/users", headers=self.h, json=self.body("nosalary1"))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "salary_required")
        # the refusal happens before the row exists: there is no account to pay by accident
        self.assertEqual(self._count("nosalary1"), 0)

    def test_zero_is_a_stated_salary_and_is_accepted(self):
        """An unpaid account is a real thing; zero is only allowed when the owner says so."""
        r = self.c.post("/api/users", headers=self.h, json=self.body("zerosalary1", salary=0))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(self._salary("zerosalary1")), 0.0)

    def test_the_salary_the_owner_typed_is_the_one_stored_and_the_history_says_so(self):
        r = self.c.post("/api/users", headers=self.h, json=self.body("paidsalary1", salary=7500))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(self._salary("paidsalary1")), 7500.0)
        hist = self.c.get(f"/api/users/{r.json()['id']}/salary-history", headers=self.h)
        self.assertEqual(hist.status_code, 200, hist.text)
        rows = hist.json()
        rows = rows.get("rows", rows) if isinstance(rows, dict) else rows
        self.assertEqual(float(rows[0]["new_salary"]), 7500.0)
        # the number the form used to hold is nobody's salary: no account carries it by default
        db = SessionLocal()
        try:
            self.assertEqual(db.query(User).filter(User.salary == 10000).count(), 0)
        finally:
            db.close()
