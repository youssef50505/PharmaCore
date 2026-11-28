"""Search helpers and the audit-log search box: wildcards are literal, Arabic-Indic digits work,
blank queries mean no filter."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_srch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'srch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog  # noqa: E402
from app.shared.search import escape_like, normalize_digits, normalize_query  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SearchHelperTests(unittest.TestCase):
    def test_digits(self):
        self.assertEqual(normalize_digits("١٢٣ ۴۵۶ abc 7"), "123 456 abc 7")

    def test_escape_like(self):
        self.assertEqual(escape_like("50%_a\\b"), "50\\%\\_a\\\\b")

    def test_normalize_query_trims_and_collapses(self):
        self.assertEqual(normalize_query("  ١٢  x \t y "), "12 x y")
        self.assertEqual(normalize_query("   "), "")
        self.assertEqual(normalize_query(None), "")


class AuditSearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for d in ["Discount 50% applied", "Discount 500 applied", "ref_1 created", "refX1 created", "Order 123 closed", "خصم على الفاتورة"]:
                db.add(AuditLog(username="admin", action="TEST_SEARCH", details=d, severity="info"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _details(self, q):
        r = self.c.get("/api/security/audit-logs", params={"action": "TEST_SEARCH", "q": q}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return sorted(x["details"] for x in r.json())

    def test_percent_is_literal(self):
        self.assertEqual(self._details("50%"), ["Discount 50% applied"])

    def test_underscore_is_literal(self):
        self.assertEqual(self._details("ref_1"), ["ref_1 created"])

    def test_arabic_indic_digits_match_ascii(self):
        self.assertEqual(self._details("١٢٣"), ["Order 123 closed"])

    def test_blank_query_is_no_filter(self):
        self.assertEqual(len(self._details("   ")), 6)

    def test_arabic_text(self):
        self.assertEqual(self._details("خصم"), ["خصم على الفاتورة"])

    def test_case_insensitive(self):
        self.assertEqual(self._details("ORDER 123"), ["Order 123 closed"])


if __name__ == "__main__":
    unittest.main()
