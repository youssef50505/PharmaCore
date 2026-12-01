"""Finance page error details: one language per response (no English glued to Arabic, no raw machine tokens). Isolated DB."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_finrtl_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, User  # noqa: E402
from app.modules.finance.api.einvoice_api import _resolve_branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

AR = {"Accept-Language": "ar"}
LATIN_WORD = re.compile(r"[A-Za-z]{3,}")


def has_arabic(s: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in s)


class FinanceErrorLanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch = db.query(User).filter(User.username == "shift").first().branch_id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "shift": ("shift", "shift123")}.items():
            cls.h[role] = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p}).json()["access_token"]}
        cls.c.put("/api/settings", json={"settings": {"cash_out_approval_threshold": "200"}}, headers=cls.h["admin"])
        db = SessionLocal()
        try:
            uid = db.query(User).filter(User.username == "shift").first().id
        finally:
            db.close()
        assert cls.c.put(f"/api/users/{uid}/permissions", json={"allow": ["finance"], "deny": []}, headers=cls.h["admin"]).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(Expense).delete()
            db.commit()
        finally:
            db.close()

    def expense(self, who, headers_extra=None, **kw):
        body = {"branch_id": self.branch, "category": "other", "description": "x", "amount": 10, "payment_method": "cash"}
        body.update(kw)
        return self.c.post("/api/finance/expenses", headers={**self.h[who], **(headers_extra or {})}, json=body)

    def test_over_limit_is_one_language(self):
        en = self.expense("shift", amount=500)
        self.assertEqual(en.status_code, 403, en.text)
        self.assertFalse(has_arabic(en.json()["detail"]), en.json())
        ar = self.expense("shift", AR, amount=500)
        self.assertTrue(has_arabic(ar.json()["detail"]), ar.json())
        self.assertIsNone(LATIN_WORD.search(ar.json()["detail"]), ar.json())
        self.assertIn("200", ar.json()["detail"])

    def test_inactive_branch_is_one_language(self):
        db = SessionLocal()
        try:
            b = Branch(name_en="Closed branch", name_ar="فرع مقفول", code="CLSD", is_active=False)
            db.add(b)
            db.commit()
            bid = b.id
        finally:
            db.close()
        en = self.expense("admin", branch_id=bid)
        self.assertEqual((en.status_code, en.json()["code"]), (400, "branch_inactive"), en.text)
        self.assertFalse(has_arabic(en.json()["detail"]), en.json())
        ar = self.expense("admin", AR, branch_id=bid)
        self.assertTrue(has_arabic(ar.json()["detail"]), ar.json())
        self.assertIsNone(LATIN_WORD.search(ar.json()["detail"]), ar.json())

    def test_month_not_finished_is_a_sentence(self):
        month = clock.today().strftime("%Y-%m")
        en = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h["admin"], json={})
        self.assertEqual((en.status_code, en.json()["code"]), (409, "month_not_finished"), en.text)
        self.assertNotIn("_", en.json()["detail"])
        ar = self.c.post(f"/api/ledger/periods/{month}/close", headers={**self.h["admin"], **AR}, json={})
        self.assertTrue(has_arabic(ar.json()["detail"]), ar.json())
        self.assertNotIn("_", ar.json()["detail"])

    def test_stale_edit_and_einvoice_branch_unlinked_in_arabic(self):
        eid = self.expense("admin", amount=20).json()["id"]
        r = self.c.put(f"/api/finance/expenses/{eid}", headers={**self.h["admin"], **AR, "If-Match": '"stale"'},
                       json={"branch_id": self.branch, "category": "other", "description": "y", "amount": 21, "payment_method": "cash"})
        self.assertEqual(r.status_code, 412, r.text)
        self.assertTrue(has_arabic(r.json()["detail"]), r.json())
        from fastapi import HTTPException
        from app.core.i18n import translate_detail
        u = User(username="nobranch", role="pharmacist", branch_id=None)
        with self.assertRaises(HTTPException) as cm:
            _resolve_branch(u, None)
        self.assertTrue(has_arabic(translate_detail(cm.exception.detail)), cm.exception.detail)


if __name__ == "__main__":
    unittest.main()
