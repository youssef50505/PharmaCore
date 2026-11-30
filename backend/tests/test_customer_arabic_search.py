"""Customer search finds every spelling of an Arabic name (أ/ا/إ, ة/ه, ى/ي, tashkeel)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'custar.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomerArabicSearchTests(unittest.TestCase):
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
        for i, (en, ar, addr) in enumerate([("Ahmed Salama", "أحمد سلامة", "شارع النيل، المنصورة"), ("Mona Hoda", "منى هدى", "الإسماعيلية")]):
            assert cls.c.post("/api/customers", headers=cls.h, json={"name_en": en, "name_ar": ar, "phone": f"0160000{i:04d}", "address": addr}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def find(self, term):
        r = self.c.get("/api/customers", headers=self.h, params={"search": term})
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json() if isinstance(r.json(), list) else r.json()["items"]
        return {x["name_en"] for x in rows}

    def test_hamza_and_alef_spellings_find_the_same_customer(self):
        for term in ("أحمد", "احمد", "إحمد", "اَحْمَد"):
            self.assertIn("Ahmed Salama", self.find(term), term)

    def test_taa_marbuta_and_haa_and_yaa_alef_maqsura(self):
        self.assertIn("Ahmed Salama", self.find("سلامه"))  # ة typed as ه
        self.assertIn("Mona Hoda", self.find("منى"))
        self.assertIn("Mona Hoda", self.find("مني"))  # ى typed as ي
        self.assertIn("Mona Hoda", self.find("الاسماعيليه"))  # address, ة as ه and no hamza

    def test_english_phone_and_code_search_still_work(self):
        self.assertIn("Ahmed Salama", self.find("ahmed"))
        self.assertIn("Mona Hoda", self.find("0160000"))
        self.assertEqual(self.find("زززززز"), set())


if __name__ == "__main__":
    unittest.main()
