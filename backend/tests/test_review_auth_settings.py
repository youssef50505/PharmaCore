"""Slice review (auth, settings, backups): settings that drive payroll and backups must be validated."""
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_review_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'review.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReviewTests(unittest.TestCase):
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

    def put(self, settings):
        return self.c.put("/api/settings", json={"settings": settings}, headers=self.h)

    def test_payroll_divisor_and_multipliers_are_validated(self):
        for key, bad in (("payroll_hours_divisor", "-5"), ("payroll_hours_divisor", "0"), ("payroll_hours_divisor", "abc"),
                         ("overtime_multiplier_day", "-1"), ("overtime_multiplier_night", "99"), ("overtime_multiplier_day", "x")):
            self.assertEqual(self.put({key: bad}).status_code, 422, f"{key}={bad}")
        self.assertEqual(self.put({"payroll_hours_divisor": "208", "overtime_multiplier_day": "1.35", "overtime_multiplier_night": "1.7"}).status_code, 200)

    def test_backup_schedule_settings_are_validated(self):
        for key, bad in (("backup_auto_enabled", "maybe"), ("backup_interval_hours", "-1"), ("backup_interval_hours", "abc"),
                         ("backup_keep_last", "0"), ("backup_keep_last", "-3"), ("backup_keep_last", "x")):
            self.assertEqual(self.put({key: bad}).status_code, 422, f"{key}={bad}")
        self.assertEqual(self.put({"backup_auto_enabled": "true", "backup_interval_hours": "24", "backup_keep_last": "14"}).status_code, 200)

    @unittest.skipIf(os.name == "nt", "posix permissions")
    def test_new_backup_file_is_private(self):
        from app.modules.platform.backups import create_backup_file
        p = create_backup_file()
        try:
            self.assertEqual(stat.S_IMODE(p.stat().st_mode) & 0o077, 0, oct(p.stat().st_mode))
        finally:
            p.unlink()


if __name__ == "__main__":
    unittest.main()
