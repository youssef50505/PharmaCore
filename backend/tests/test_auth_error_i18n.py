"""Sign-in, session and PIN errors answer in Arabic when the caller asks for it; protocol tokens stay as they are."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_authi18n_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ai.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.models import LoginThrottle  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

AR = {"Accept-Language": "ar"}


class AuthErrorI18nTests(unittest.TestCase):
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

    def test_wrong_password_is_arabic_only_on_request(self):
        body = {"username": "admin", "password": "wrong-password"}
        en = self.client.post("/api/auth/login", json=body)
        ar = self.client.post("/api/auth/login", json=body, headers=AR)
        self.assertEqual(en.status_code, 401)
        self.assertEqual(en.json()["detail"], "Invalid username or password.")
        self.assertEqual(ar.json()["detail"], "اسم المستخدم أو كلمة المرور غلط.")
        self.assertEqual(ar.json()["code"], "invalid_credentials")

    def test_missing_and_bad_token(self):
        r = self.client.get("/api/auth/me", headers=AR)
        self.assertEqual(r.json()["detail"], "لازم تسجّل الدخول الأول.")
        r = self.client.get("/api/auth/me", headers={**AR, "Authorization": "Bearer not.a.token"})
        self.assertEqual(r.json()["code"], "token_invalid")
        self.assertIn("غير صالح", r.json()["detail"])

    def test_throttle_message_keeps_the_seconds(self):
        out = translate_detail("Too many failed attempts. Try again in 42 seconds.")
        self.assertIn("42", out)
        self.assertIn("جرّب تاني", out)

    def test_permission_messages(self):
        self.assertIn("admin", translate_detail("Permission denied. Required role: admin"))
        self.assertIn("finance", translate_detail("Permission denied. Required permission: finance"))

    def test_protocol_tokens_are_untouched(self):
        for token in ("session_closed", "session_locked", "no_session", "setup_already_done"):
            self.assertEqual(translate_detail(token), token)


if __name__ == "__main__":
    unittest.main()
