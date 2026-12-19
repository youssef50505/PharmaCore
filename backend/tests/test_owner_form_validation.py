"""Server-side limits on owner-owned forms: lengths match the columns, money is bounded and finite,
text is trimmed, Arabic-Indic digits in numbers are read as the number typed, and anything that is not a
number is refused with an Arabic 422 (never a 500)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_val_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'val.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import D  # noqa: E402


class FormValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        sec.clear_failed_logins("login:admin")
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        # The 422 used to answer Arabic whoever asked, because the handler built it without the request. It follows
        # Accept-Language now, so a test that asserts the Arabic sentence has to ask for Arabic out loud.
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}", "Accept-Language": "ar"}

    def user(self, **kw):
        d = {"username": "newemp", "password": "longenough1", "full_name_en": "New Emp", "full_name_ar": "موظف جديد", "role": "pharmacist", "branch_id": 1}
        d.update(kw)
        return d

    def assert_422(self, r):
        self.assertEqual(r.status_code, 422, r.text)
        self.assertTrue(any("\u0600" <= ch <= "\u06ff" for ch in r.json()["detail"]), r.text)

    def test_user_create_limits(self):
        for kw in (
            {"full_name_en": "x" * 121},
            {"full_name_ar": "ع" * 121},
            {"full_name_en": "   "},
            {"username": "u" * 61},
            {"username": "bad name!"},
            {"email": "e" * 121},
            {"phone": "1" * 41},
            {"salary": 1e12},
            {"salary": -1},
            {"shift_schedule": "s" * 121},
        ):
            self.assert_422(self.c.post("/api/users", headers=self.h, json=self.user(**kw)))

    def test_user_update_limits(self):
        for kw in ({"full_name_en": "x" * 121}, {"salary": 1e12}, {"overtime_multiplier": 1000}, {"overtime_limit_hours": 10000}, {"phone": "1" * 41}, {"email": "e" * 121}, {"full_name_ar": " "}):
            self.assert_422(self.c.put("/api/users/2", headers=self.h, json=kw))

    def test_arabic_digits_and_infinity(self):
        # the counter is Arabic RTL: ٥٠٠٠ in a salary box is a clerk typing, and it is read as 5000, not refused
        r = self.c.put("/api/users/2", headers=self.h, json={"salary": "٥٠٠٠"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(D(str(db.get(User, 2).salary)), D("5000"))
        finally:
            db.close()
        # a number with anything else in it is still refused, in Arabic, whether its digits are Arabic or Latin
        self.assert_422(self.c.put("/api/users/2", headers=self.h, json={"salary": "٥٠٠٠ ريال"}))
        self.assert_422(self.c.put("/api/users/2", headers=self.h, json={"salary": "5000 ريال"}))
        r = self.c.post("/api/advances", headers=self.h, content='{"user_id":2,"amount":1e999,"advance_date":"2026-01-01"}')
        self.assert_422(r)

    def test_new_messages_are_arabic(self):
        from app.core.errors import _MESSAGES
        self.assertIn("string_pattern_mismatch", _MESSAGES)
        r = self.c.post("/api/users", headers=self.h, json=self.user(username="bad name!"))
        self.assertIn("الصيغة", r.json()["detail"])

    def test_branch_limits(self):
        base = {"name_en": "B", "name_ar": "ف", "code": "ZZ1"}
        for kw in ({"name_en": "x" * 121}, {"code": "c" * 31}, {"address": "a" * 256}, {"phone": "1" * 41}, {"manager_name": "m" * 121}, {"name_ar": "   "}, {"code": "a b"}):
            self.assert_422(self.c.post("/api/branches", headers=self.h, json={**base, **kw}))
        for kw in ({"address": "a" * 256}, {"name_en": "x" * 121}):
            self.assert_422(self.c.patch("/api/branches/1", headers=self.h, json=kw))

    def test_shift_and_expense_money(self):
        self.assert_422(self.c.post("/api/shifts/open", headers=self.h, json={"opening_cash": 1e12}))
        self.assert_422(self.c.post("/api/finance/expenses", headers=self.h, json={"branch_id": 1, "category": "c" * 61, "description": "x", "amount": 5}))
        self.assert_422(self.c.post("/api/finance/expenses", headers=self.h, json={"branch_id": 1, "category": "rent", "description": "x" * 256, "amount": 5}))
        self.assert_422(self.c.post("/api/finance/expenses", headers=self.h, json={"branch_id": 1, "category": "rent", "description": "x", "amount": 1e12}))

    def test_bonus_and_leave(self):
        self.assert_422(self.c.put("/api/payroll/bonus", headers=self.h, json={"user_id": 2, "month": "2026-01", "amount": 1e12}))
        self.assert_422(self.c.put("/api/payroll/bonus", headers=self.h, json={"user_id": 2, "month": "2026-01", "amount": 5, "note": "n" * 300}))

    def test_trimmed_names_saved(self):
        r = self.c.post("/api/users", headers=self.h, json=self.user(username="trimmed1", full_name_en="  Padded Name  "))
        self.assertIn(r.status_code, (200, 201), r.text)
        self.assertEqual(r.json().get("full_name_en", "Padded Name"), "Padded Name")


class ValidationErrorLanguageTests(unittest.TestCase):
    """The 422 was Arabic whatever the caller asked for, and that was the bug. It follows `Accept-Language` now, and
    this pins both directions: no header means English, `ar` means Arabic, and the sentence is never the other one."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        sec.clear_failed_logins("login:admin")
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.auth = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @staticmethod
    def _has_arabic(text):
        return any("\u0600" <= ch <= "\u06ff" for ch in text)

    def _post(self, headers):
        body = {"username": "newemp", "password": "longenough1", "full_name_en": "New Emp",
                "full_name_ar": "موظف جديد", "role": "pharmacist", "branch_id": 1, "salary": "not a number"}
        return self.c.post("/api/users", headers={**self.auth, **headers}, json=body)

    def test_no_language_header_answers_english(self):
        r = self._post({})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertFalse(self._has_arabic(r.json()["detail"]), r.text)
        self.assertIn("Invalid request data", r.json()["detail"])

    def test_english_answers_english(self):
        r = self._post({"Accept-Language": "en"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertFalse(self._has_arabic(r.json()["detail"]), r.text)

    def test_arabic_answers_arabic(self):
        r = self._post({"Accept-Language": "ar"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("بيانات غير صالحة", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()