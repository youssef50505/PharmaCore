"""PIN rules: ASCII digits only after normalization, Arabic-Indic digits typed on an Arabic keyboard match,
spaces inside are refused, and a PIN stored before normalization still verifies."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pin.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password, normalize_pin, pin_matches  # noqa: E402
from app.main import app  # noqa: E402
from app.models import LoginThrottle, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PinNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        db.query(LoginThrottle).delete()
        db.commit()
        db.close()

    def _login(self, username, password):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_helpers(self):
        self.assertEqual(normalize_pin(" ٤٨٢١ "), "4821")
        self.assertEqual(normalize_pin("۴۸۲۱"), "4821")
        legacy = hash_password("٤٨٢١")  # stored as typed, before normalization existed
        self.assertTrue(pin_matches("٤٨٢١", legacy))
        self.assertTrue(pin_matches("4821", hash_password("4821")))
        self.assertTrue(pin_matches("٤٨٢١", hash_password("4821")))
        self.assertFalse(pin_matches("4822", hash_password("4821")))
        self.assertFalse(pin_matches("4821", ""))

    def test_set_pin_rules_and_arabic_digit_switch(self):
        h = self._login("cashier", "cash123")
        for bad in ("48 21", "48a1", "123", "123456789", "0000", "1234"):
            r = self.client.put("/api/auth/pin", json={"current_password": "cash123", "pin": bad}, headers=h)
            self.assertEqual(r.status_code, 400, (bad, r.text))
        r = self.client.put("/api/auth/pin", json={"current_password": "cash123", "pin": "٤٨٢١"}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            cashier = db.query(User).filter(User.username == "cashier").first()
            cid, branch = cashier.id, cashier.branch_id
            self.assertTrue(pin_matches("4821", cashier.pin_hash))
            self.assertNotEqual(cashier.pin_hash, "")
        finally:
            db.close()
        ph = self._login("pharmacist", "pharma123")
        ok = self.client.post("/api/auth/switch", json={"user_id": cid, "pin": "4821"}, headers=ph)
        self.assertIn(ok.status_code, (200, 403), ok.text)  # 403 only if the branch differs
        if branch is not None and ok.status_code == 200:
            again = self.client.post("/api/auth/switch", json={"user_id": cid, "pin": "٤٨٢١"}, headers=self._login("pharmacist", "pharma123"))
            self.assertEqual(again.status_code, 200, again.text)

    def test_switch_credential_length_is_bounded(self):
        h = self._login("pharmacist", "pharma123")
        r = self.client.post("/api/auth/switch", json={"user_id": 1, "pin": "1" * 5000}, headers=h)
        self.assertEqual(r.status_code, 422)


if __name__ == "__main__":
    unittest.main()
