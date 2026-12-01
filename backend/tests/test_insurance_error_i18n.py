"""Insurance accounts: every owner-facing error answers in Arabic when the app asks for Arabic.

English stays the default; the status and machine `code` never change. Text comes from app/core/i18n.py.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_insi18n_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'insi18n.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

AR = {"Accept-Language": "ar"}


def _has_arabic(s: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in s)


class InsuranceErrorI18nTests(unittest.TestCase):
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

    def company(self, name, headers=None):
        return self.c.post("/api/insurance/companies", headers=headers or self.h,
                           json={"name_en": name, "name_ar": "", "kind": "insurer", "default_coverage_pct": 80})

    def test_TC_INS_ERR_01_duplicate_company_arabic_only_when_asked(self):
        self.assertEqual(self.company("Misr Care").status_code, 200)
        r = self.company("Misr Care")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "insurance_company_exists"))
        self.assertEqual(r.json()["detail"], "A company with this name already exists.")
        r = self.company("Misr Care", {**self.h, **AR})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "insurance_company_exists"))
        self.assertTrue(_has_arabic(r.json()["detail"]), r.text)

    def test_TC_INS_ERR_02_unknown_company_statement_and_settlement(self):
        for method, url, body in (("get", "/api/insurance/companies/99999/statement", None),
                                  ("post", "/api/insurance/companies/99999/settlements", {"amount": 5, "method": "cash"})):
            r = self.c.request(method, url, headers={**self.h, **AR}, json=body)
            self.assertEqual((r.status_code, r.json()["code"]), (404, "insurance_company_not_found"), r.text)
            self.assertEqual(r.json()["detail"], "شركة التأمين مش موجودة.")

    def test_TC_INS_ERR_03_settlement_more_than_owed_is_arabic_with_amount(self):
        cid = self.company("Owed Co").json()["id"]
        r = self.c.post(f"/api/insurance/companies/{cid}/settlements", headers={**self.h, **AR}, json={"amount": 10, "method": "bank"})
        self.assertEqual((r.status_code, r.json()["code"]), (400, "settlement_exceeds_outstanding"), r.text)
        self.assertTrue(_has_arabic(r.json()["detail"]) and "0.00" in r.json()["detail"], r.text)
        r = self.c.post(f"/api/insurance/companies/{cid}/settlements", headers=self.h, json={"amount": 10, "method": "bank"})
        self.assertEqual(r.json()["detail"], "The company owes 0.00; cannot settle more.")

    def test_TC_INS_ERR_04_every_insurance_service_sentence_is_in_the_catalog(self):
        import re
        src = (Path(__file__).resolve().parent.parent / "app/modules/pos/insurance_service.py").read_text(encoding="utf-8")
        for m in re.finditer(r'ApiError\(\d+, "[a-z_]+", "([^"{]+)"\)', src):
            self.assertNotEqual(translate_detail(m.group(1)), m.group(1), f"no Arabic for: {m.group(1)}")


if __name__ == "__main__":
    unittest.main()
