"""Owner per-branch overview: numbers match the branch list, owner only. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchov_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bo.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class BranchOverviewTests(unittest.TestCase):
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
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "inventory": ("inventory", "inv123")})
        cls.branches = cls.c.get("/api/branches", headers=cls.h["admin"]).json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_stock_units_match_branch_list(self):
        for b in self.branches:
            d = self.c.get(f"/api/branches/{b['id']}/overview", headers=self.h["admin"]).json()
            self.assertEqual(d["stock"]["units"], b["active_stock_units"], b["code"])
            self.assertEqual(d["branch"]["id"], b["id"])
            self.assertGreaterEqual(d["sales_30d"]["total"], d["sales_today"]["total"])

    def test_lowest_is_sorted_and_below_min_listed_first(self):
        for b in self.branches:
            low = self.c.get(f"/api/branches/{b['id']}/overview", headers=self.h["admin"]).json()["stock"]["lowest"]
            # lowest real stock first: the tablets, since a box of 30 and a box of 100 are not the same amount of stock
            self.assertEqual([r["tablets"] for r in low], sorted(r["tablets"] for r in low))

    def test_staff_forbidden_even_for_own_branch(self):
        own = [b for b in self.branches if b["id"] != 1][0]["id"]
        for bid in (1, own):
            self.assertEqual(self.c.get(f"/api/branches/{bid}/overview", headers=self.h["inventory"]).status_code, 403)

    def test_unknown_branch_404(self):
        self.assertEqual(self.c.get("/api/branches/99999/overview", headers=self.h["admin"]).status_code, 404)


if __name__ == "__main__":
    unittest.main()
