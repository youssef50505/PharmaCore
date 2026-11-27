"""Production seed guarantee: with demo data off (a real pharmacy install), the seed creates
only the owner account and the main branch - never the well-known demo logins."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seedprod_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seedprod.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# Demo-only logins from app/seed.py's demo dataset (the login page tiles show some of these).
DEMO_USERNAMES = {"pharmacist", "cashier", "inventory", "shift", "assistant", "delivery"}


class ProductionSeedTests(unittest.TestCase):
    def setUp(self):
        self._demo = os.environ.get("PHARMACORE_DEMO_DATA")
        self._admin_pw = os.environ.get("PHARMACORE_ADMIN_PASSWORD")
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        os.environ["PHARMACORE_ADMIN_PASSWORD"] = "Owner-pass-2026"
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        self.db = SessionLocal()

    def tearDown(self):
        self.db.close()
        if self._demo is None:
            os.environ.pop("PHARMACORE_DEMO_DATA", None)
        else:
            os.environ["PHARMACORE_DEMO_DATA"] = self._demo
        if self._admin_pw is None:
            os.environ.pop("PHARMACORE_ADMIN_PASSWORD", None)
        else:
            os.environ["PHARMACORE_ADMIN_PASSWORD"] = self._admin_pw

    def test_no_demo_users_in_production_seed(self):
        seed_database(self.db)
        usernames = {u.username for u in self.db.query(User).all()}
        self.assertEqual(usernames, {"admin"})
        self.assertTrue(usernames.isdisjoint(DEMO_USERNAMES))
        self.assertEqual(self.db.query(Branch).count(), 1)

    def test_demo_seed_only_in_demo_mode(self):
        os.environ["PHARMACORE_DEMO_DATA"] = "1"
        seed_database(self.db)
        usernames = {u.username for u in self.db.query(User).all()}
        self.assertTrue({"pharmacist", "cashier"}.issubset(usernames))


if __name__ == "__main__":
    unittest.main()
