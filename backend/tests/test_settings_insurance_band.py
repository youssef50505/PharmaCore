"""Payroll insurance band: a floor above a non-zero ceiling is a typo, and the ceiling silently
wins (base = min(max(gross, floor), ceiling)), so the settings must refuse it (D55)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_insband_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'insband.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class InsuranceBandTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def tearDown(self):
        # the suite shares one database: leave the band as the seed has it (no floor, no ceiling)
        self.put({"payroll_insurance_floor": "0", "payroll_insurance_ceiling": "0"})

    def put(self, s):
        return self.c.put("/api/settings", json={"settings": s}, headers=self.h["admin"])

    def test_floor_above_ceiling_is_rejected_in_one_request(self):
        r = self.put({"payroll_insurance_floor": "5000", "payroll_insurance_ceiling": "3000"})
        self.assertEqual(r.status_code, 422, r.text)

    def test_floor_above_the_saved_ceiling_is_rejected(self):
        self.assertEqual(self.put({"payroll_insurance_floor": "0", "payroll_insurance_ceiling": "3000"}).status_code, 200)
        self.assertEqual(self.put({"payroll_insurance_floor": "5000"}).status_code, 422)
        self.assertEqual(self.put({"payroll_insurance_floor": "2000"}).status_code, 200)

    def test_zero_ceiling_means_no_ceiling(self):
        self.assertEqual(self.put({"payroll_insurance_floor": "0", "payroll_insurance_ceiling": "0"}).status_code, 200)
        self.assertEqual(self.put({"payroll_insurance_floor": "9000"}).status_code, 200)


if __name__ == "__main__":
    unittest.main()
