"""An unknown settings key is refused instead of answering 200 and looking saved.

`PUT /api/settings` accepted any key that matched the name pattern, answered 200, and stored it as a new row the
settings page then listed as a real setting, while the key the owner meant to change kept its old value. A typo
in the tax rate therefore looked saved. Invalid values were already refused with 422 `settings_invalid`; an
unknown name now takes the same path and names the key.

A key is still accepted when the app has a place for it: a validator exists, another page owns it (the receipt
logo, a user's alert mutes), or it is already stored, so a flag some earlier page created never becomes
unsavable. The tests below cover both directions, and that one bad key refuses the whole request rather than
saving the good half.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_settings_keys_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'settings_keys.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SettingsUnknownKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # a flag an earlier page created: not in the validators, not in the seed, already stored
            db.add(SystemSetting(key="legacy_page_flag", value="1"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def put(self, settings):
        return self.c.put("/api/settings", headers=self.h, json={"settings": settings})

    def current(self):
        r = self.c.get("/api/settings", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_an_unknown_key_is_refused_and_nothing_is_stored(self):
        r = self.put({"not_a_real_key": "1"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("unknown setting name", r.text)
        self.assertIn("not_a_real_key", r.text, "the refusal must name the key the client sent")
        self.assertNotIn("not_a_real_key", self.current())

    def test_a_typo_does_not_move_the_real_setting(self):
        before = self.current()["tax_rate"]
        r = self.put({"tax_rat": "15"})  # one letter short of tax_rate
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.current()["tax_rate"], before, "the real key must be untouched")
        self.assertNotIn("tax_rat", self.current())

    def test_a_known_key_still_saves(self):
        r = self.put({"tax_rate": "15"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.current()["tax_rate"], "15")

    def test_a_key_another_page_owns_still_saves(self):
        logo = "data:image/png;base64,iVBORw0KGgo="
        r = self.put({"pharmacy_logo": logo})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.current()["pharmacy_logo"], logo)

    def test_a_key_the_attendance_page_owns_still_saves(self):
        """The auto-checkout flag has no validator here: the HR module owns it. It must not read as a typo."""
        r = self.put({"attendance_auto_checkout": "false"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.current()["attendance_auto_checkout"], "false")

    def test_a_stored_key_this_module_does_not_know_stays_writable(self):
        r = self.put({"legacy_page_flag": "0"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.current()["legacy_page_flag"], "0")

    def test_one_unknown_key_refuses_the_whole_request(self):
        before = self.current()["near_expiry_days"]
        r = self.put({"near_expiry_days": "90", "not_a_real_key": "1"})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.current()["near_expiry_days"], before, "the good key must not be saved on its own")


if __name__ == "__main__":
    unittest.main()
