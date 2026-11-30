"""Delivery-role staff show up as POS drivers automatically (no duplicates, deactivation follows)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drv_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'drv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Driver, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DriversFromStaffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def drivers(self):
        self.assertEqual(self.c.post("/api/drivers/sync", headers=self.h).status_code, 200)
        r = self.c.get("/api/drivers", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_delivery_staff_become_drivers_once(self):
        with SessionLocal() as db:
            u = db.query(User).filter(User.role == "delivery").first()
            name, phone = u.full_name_ar, u.phone
        first = self.drivers()
        self.assertEqual([d["name"] for d in first].count(name), 1)
        self.assertEqual(len(self.drivers()), len(first))  # second call adds nothing
        self.assertTrue(any(d["phone"] == phone and d["is_active"] for d in first))

    def test_manual_driver_same_phone_not_duplicated_and_deactivation_follows(self):
        with SessionLocal() as db:
            u = db.query(User).filter(User.role == "delivery").first()
            uid = u.id
        r = self.c.post("/api/drivers", json={"name": "Hand added", "phone": "01555550000"}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            n = db.query(Driver).count()
            u = db.get(User, uid)
            u.is_active = False
            db.commit()
        after = self.drivers()
        self.assertEqual(len(after), n)
        with SessionLocal() as db:
            ph = db.get(User, uid).phone
        self.assertFalse([d for d in after if d["phone"] == ph and d["is_active"]])
        self.assertTrue([d for d in after if d["name"] == "Hand added" and d["is_active"]])

    def test_get_drivers_does_not_write(self):
        with SessionLocal() as db:
            before = db.query(Driver).count()
        self.c.get("/api/drivers", headers=self.h)
        with SessionLocal() as db:
            self.assertEqual(db.query(Driver).count(), before)


if __name__ == "__main__":
    unittest.main()
