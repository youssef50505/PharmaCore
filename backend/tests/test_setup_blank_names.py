"""First-run wizard: a branch or owner name of only spaces is refused, and the names are stored trimmed (D59)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_setup_blank_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'setupblank.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient
from app.modules.auth.setup_token import TOKEN_HEADER, ensure_setup_token  # the one-time setup code (#1975)  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, User  # noqa: E402

PAYLOAD = {
    "pharmacy_name_ar": "صيدلية النور", "pharmacy_name_en": "El Noor Pharmacy",
    "branch_name_ar": "الفرع الرئيسي", "branch_name_en": "Main Branch",
    "owner_username": "owner", "owner_full_name_ar": "أحمد المالك", "owner_full_name_en": "Ahmed Owner",
    "owner_password": "Str0ng-Pass!", "currency": "EGP", "currency_symbol_ar": "ج.م", "tax_rate": "14", "working_hours": "",
}


class SetupBlankNameTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_1_blank_names_are_refused_and_nothing_is_created(self):
        for field in ("branch_name_ar", "branch_name_en", "owner_full_name_ar", "owner_full_name_en"):
            r = self.client.post("/api/setup/bootstrap", json={**PAYLOAD, field: "   "}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
            self.assertEqual(r.status_code, 422, f"{field}: {r.text}")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(User).count(), 0)
            self.assertEqual(db.query(Branch).count(), 0)
        finally:
            db.close()

    def test_2_names_are_stored_trimmed(self):
        r = self.client.post("/api/setup/bootstrap", json={**PAYLOAD, "branch_name_en": "  Main Branch  ", "owner_full_name_en": " Ahmed Owner "}, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Branch).one().name_en, "Main Branch")
            self.assertEqual(db.query(User).one().full_name_en, "Ahmed Owner")
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
