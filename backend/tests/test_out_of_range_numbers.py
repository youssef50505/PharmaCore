"""A huge number in a query (id, offset) is a 400 `value_out_of_range`, never a 500."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_oor_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

HUGE = "99999999999999999999"


class OutOfRangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        t = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": "Bearer " + t}

    def test_huge_numbers_are_400(self):
        for url in (f"/api/finance/summary?branch_id={HUGE}", f"/api/finance/expenses?branch_id={HUGE}",
                    f"/api/reports/profit-loss?branch_id={HUGE}", f"/api/reports/vat?branch_id={HUGE}",
                    f"/api/purchases?offset={HUGE}", f"/api/leaves?user_id={HUGE}", f"/api/advances?offset={HUGE}",
                    f"/api/shifts?branch_id={HUGE}", f"/api/delivery/queue?branch_id={HUGE}"):
            r = self.c.get(url, headers=self.h)
            self.assertEqual(r.status_code, 400, (url, r.text))
            self.assertEqual(r.json()["code"], "value_out_of_range")

    def test_arabic_message(self):
        r = self.c.get(f"/api/finance/summary?branch_id={HUGE}", headers={**self.h, "Accept-Language": "ar"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("رقم", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
