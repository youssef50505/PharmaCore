"""Reports API contract: an unknown branch id is a 400 branch_invalid on every branch-filtered report,
never an empty 200 and never (for 0 / negative ids) a silent all-branches report. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_repbranch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'repbranch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

ENDPOINTS = [
    "/api/reports/analytics",
    "/api/reports/employee-sales",
    "/api/reports/export?report_type=sales&fmt=xlsx",
    "/api/reports/profit-loss",
    "/api/reports/vat",
    "/api/reports/product-movement",
]


class ReportsBranchContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.h = login_headers(cls.client, {"admin": ("admin", "admin123")})["admin"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _get(self, url, branch):
        sep = "&" if "?" in url else "?"
        return self.client.get(f"{url}{sep}branch_id={branch}", headers=self.h)

    def test_unknown_branch_is_400_branch_invalid(self):
        for url in ENDPOINTS:
            for bad in (999999, 0, -1):
                with self.subTest(url=url, branch=bad):
                    r = self._get(url, bad)
                    self.assertEqual(r.status_code, 400, r.text)
                    self.assertEqual(r.json().get("code"), "branch_invalid", r.text)

    def test_real_branch_still_works(self):
        for url in ENDPOINTS:
            with self.subTest(url=url):
                self.assertEqual(self._get(url, self.branch_id).status_code, 200)

    def test_no_branch_means_all_branches(self):
        for url in ENDPOINTS:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url, headers=self.h).status_code, 200)

    def test_branch_error_message_is_arabic_when_asked(self):
        r = self.client.get("/api/reports/analytics?branch_id=999999", headers={**self.h, "Accept-Language": "ar"})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(any("؀" <= c <= "ۿ" for c in r.json()["detail"]), r.text)


if __name__ == "__main__":
    unittest.main()
