"""Rota weekly-off sync must store a long day list: an employee with a single
slot has six free days, and the joined full day names pass 40 characters —
over the old VARCHAR(40). SQLite allowed it silently; PostgreSQL raised
StringDataRightTruncation (500) before users.weekly_off was widened to 120.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rotalen_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rota_len.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import RotaEntry, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class WeeklyOffLengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.cashier = db.query(User).filter(User.username == "cashier").first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_single_slot_employee_syncs_six_free_days(self):
        db = SessionLocal()
        db.query(RotaEntry).delete()
        db.commit()
        db.close()

        # one slot on Monday (weekday 0) -> six free days, joined names longer than 40 chars
        r = self.c.post("/api/rota", json={"user_id": self.cashier, "weekday": 0, "start_time": "09:00", "end_time": "17:00"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)

        r = self.c.post("/api/rota/sync-weekly-off", json={"user_id": self.cashier, "direction": "rota_to_off"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        weekly_off = r.json()["weekly_off"]
        self.assertGreater(len(weekly_off), 40)
        self.assertEqual(len(weekly_off.split(",")), 6)

        db = SessionLocal()
        try:
            stored = db.query(User).filter(User.id == self.cashier).first().weekly_off
        finally:
            db.close()
        self.assertEqual(stored, weekly_off)

    def test_weekly_off_column_is_wide_enough(self):
        self.assertGreaterEqual(User.__table__.c.weekly_off.type.length, 120)


if __name__ == "__main__":
    unittest.main()
