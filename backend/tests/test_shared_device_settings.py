"""Shared single-device mode settings: seeded defaults, read access, admin-only update."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shared_settings_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'shared_settings.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_database  # noqa: E402

DEFAULTS = {
    "shared_device_mode": "false",
    "session_pin_required": "false",
    "session_idle_lock_minutes": "10",
    "session_idle_grace_minutes": "2",
    "session_max_hours": "14",
}


class SharedDeviceSettingsTests(unittest.TestCase):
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
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_01_seed_includes_shared_device_defaults(self):
        r = self.c.get("/api/settings", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        body = r.json()
        for key, value in DEFAULTS.items():
            self.assertEqual(body.get(key), value, key)

    def test_02_any_logged_in_user_can_read_settings(self):
        r = self.c.get("/api/settings", headers=self.h["cashier"])
        self.assertEqual(r.status_code, 200)
        self.assertIn("shared_device_mode", r.json())

    def test_03_admin_can_update_shared_device_settings(self):
        r = self.c.put(
            "/api/settings",
            json={"settings": {"shared_device_mode": "true", "session_idle_lock_minutes": "15"}},
            headers=self.h["admin"],
        )
        self.assertEqual(r.status_code, 200)
        body = self.c.get("/api/settings", headers=self.h["admin"]).json()
        self.assertEqual(body["shared_device_mode"], "true")
        self.assertEqual(body["session_idle_lock_minutes"], "15")

    def test_04_non_admin_cannot_update_settings(self):
        r = self.c.put(
            "/api/settings",
            json={"settings": {"shared_device_mode": "true"}},
            headers=self.h["cashier"],
        )
        self.assertEqual(r.status_code, 403)

    def test_05_invalid_values_rejected(self):
        for bad in (
            {"shared_device_mode": "yes"},
            {"session_idle_lock_minutes": "0"},
            {"session_idle_lock_minutes": "999"},
            {"session_idle_grace_minutes": "-1"},
            {"session_max_hours": "abc"},
        ):
            r = self.c.put("/api/settings", json={"settings": bad}, headers=self.h["admin"])
            self.assertEqual(r.status_code, 422, bad)

    def test_06_valid_values_normalized_and_saved(self):
        r = self.c.put(
            "/api/settings",
            json={"settings": {"session_idle_lock_minutes": " 8 ", "session_pin_required": "true"}},
            headers=self.h["admin"],
        )
        self.assertEqual(r.status_code, 200)
        body = self.c.get("/api/settings", headers=self.h["admin"]).json()
        self.assertEqual(body["session_idle_lock_minutes"], "8")
        self.assertEqual(body["session_pin_required"], "true")


if __name__ == "__main__":
    unittest.main()
