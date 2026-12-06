"""Customers and patients: every error detail on this page answers in Arabic when the app asks for Arabic.

English stays the default (the HTTP status and the machine `code` never change); the Arabic text comes from
app/core/i18n.py, the same catalog the shifts and admin routers use.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custi18n_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custi18n.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

AR = {"Accept-Language": "ar"}


def _has_arabic(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in s)


class CustomerErrorI18nTests(unittest.TestCase):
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
        cls.branch_id = cls.c.get("/api/auth/me", headers=cls.h).json().get("branch_id") or 1

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def make(self, phone, name="Test Customer"):
        return self.c.post("/api/customers", headers=self.h, json={"name_en": name, "phone": phone, "address": "Cairo"})

    def test_TC_CUST_ERR_01_duplicate_phone_is_arabic_only_when_asked(self):
        self.assertEqual(self.make("01055550101").status_code, 200)
        r = self.make("01055550101")
        self.assertEqual((r.status_code, r.json().get("code")), (409, "customer_phone_shared"), r.text)
        self.assertTrue(r.json()["detail"].startswith("This number is already on file for "), r.json()["detail"])
        r = self.c.post("/api/customers", headers={**self.h, **AR}, json={"name_en": "Dup", "phone": "01055550101", "address": "Cairo"})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["code"], "customer_phone_shared")
        self.assertTrue(r.json()["detail"].startswith("الرقم ده مسجل بالفعل للعميل "), r.json()["detail"])

    def test_TC_CUST_ERR_02_x_ui_lang_header_also_switches(self):
        self.assertEqual(self.make("01055550102").status_code, 200)
        r = self.c.post("/api/customers", headers={**self.h, "X-UI-Lang": "ar"}, json={"name_en": "Dup", "phone": "01055550102", "address": "Cairo"})
        self.assertTrue(r.json()["detail"].startswith("الرقم ده مسجل بالفعل للعميل "), r.json()["detail"])

    def test_TC_CUST_ERR_03_invalid_phone_and_blank_name_are_arabic(self):
        r = self.c.post("/api/customers", headers={**self.h, **AR}, json={"name_en": "X", "phone": "not a phone", "address": "Cairo"})
        self.assertEqual(r.json()["code"], "customer_phone_invalid")
        self.assertTrue(_has_arabic(r.json()["detail"]), r.json())
        r = self.c.post("/api/customers", headers={**self.h, **AR}, json={"name_en": "   ", "phone": "01055550103", "address": "Cairo"})
        self.assertEqual(r.json()["code"], "customer_name_required")
        self.assertEqual(r.json()["detail"], "اسم العميل مينفعش يكون فاضي.")

    def test_TC_CUST_ERR_04_payment_errors_are_arabic_and_keep_the_amount(self):
        cid = self.make("01055550104").json()["id"]
        # the customer owes nothing, so any payment is refused; card never needs an open drawer
        r = self.c.post(f"/api/customers/{cid}/payments", headers={**self.h, **AR},
                        json={"amount": 250, "method": "card", "branch_id": self.branch_id, "note": "", "idempotency_key": "k-err-1"})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "payment_exceeds_debt"), r.text)
        self.assertTrue(_has_arabic(r.json()["detail"]), r.json())
        self.assertIn("0.00", r.json()["detail"])
        r = self.c.post(f"/api/customers/{cid}/payments", headers={**self.h, **AR},
                        json={"amount": 10, "method": "cheque", "branch_id": self.branch_id, "note": "", "idempotency_key": "k-err-2"})
        self.assertEqual(r.json()["code"], "payment_method_invalid")
        self.assertEqual(r.json()["detail"], "طريقة الدفع لازم تكون كاش أو كارت أو إنستا باي أو محفظة.")

    def test_TC_CUST_ERR_05_bad_statement_date_is_arabic(self):
        cid = self.make("01055550105").json()["id"]
        r = self.c.get(f"/api/customers/{cid}/statement?from=2026-13-01", headers={**self.h, **AR})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "date_invalid"), r.text)
        self.assertTrue(_has_arabic(r.json()["detail"]), r.json())
        self.assertIn("from", r.json()["detail"])

    def test_TC_CUST_ERR_06_unknown_customer_is_arabic(self):
        r = self.c.get("/api/customers/999999/statement", headers={**self.h, **AR})
        self.assertEqual((r.status_code, r.json().get("code")), (404, "customer_not_found"), r.text)
        self.assertEqual(r.json()["detail"], "العميل مش موجود.")


if __name__ == "__main__":
    unittest.main()
