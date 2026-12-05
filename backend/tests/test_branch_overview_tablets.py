"""The owner's branch page counts the loose tablets of an opened box, the same rule the rest of the app uses.

The repro from #1260: a medicine 3 x 10 with min_stock 1 and one batch holding quantity 0 and loose_units 25, expiring
in 20 days. The overview summed MedicineBatch.quantity alone three times, so that batch contributed nothing to the
stock total, nothing to the expiring total, and the branch looked like it held zero of that medicine. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_branchtab_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'bt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

PACK = 30  # 3 strips of 10


class BranchOverviewTabletTests(unittest.TestCase):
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
        # a branch of its own, so the lowest list is only what these tests put there
        made = cls.c.post("/api/branches", headers=cls.h["admin"],
                          json={"name_en": "Tablet Branch", "name_ar": "فرع الأقراص", "code": "BR-TABS"})
        assert made.status_code == 200, made.text
        cls.branch = made.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def overview(self, bid=None):
        r = self.c.get(f"/api/branches/{bid or self.branch}/overview", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["stock"]

    def batch(self, tag, boxes, loose, days=20, bid=None, min_stock=1):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=3, selling_price=6, min_stock=min_stock, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=bid or self.branch, batch_number="L-" + tag,
                              expiry_date=clock.today() + timedelta(days=days), quantity=boxes, initial_quantity=boxes,
                              loose_units=loose, purchase_price=3, selling_price=6, status="active")
            db.add(b)
            db.commit()
            return m.id, b.id
        finally:
            db.close()

    def test_an_opened_box_is_in_the_branch_stock_and_in_what_expires_soon(self):
        before = self.overview()
        mid, _ = self.batch("BT1", 0, 25)
        after = self.overview()
        # 25 loose tablets are 25 tablets of stock, and they expire in 20 days
        self.assertEqual(after["tablets"] - before["tablets"], 25)
        self.assertEqual(after["expiring_60d_tablets"] - before["expiring_60d_tablets"], 25)
        self.assertEqual(after["loose_units"] - before["loose_units"], 25)
        # boxes stay boxes: an opened box is not a whole box
        self.assertEqual(after["units"], before["units"])
        self.assertEqual((after["unit"], after["loose_unit"]), ("box", "tablet"))

    def test_the_lowest_list_reports_the_tablets_not_zero(self):
        mid, _ = self.batch("BT2", 0, 25)
        rows = {r["medicine_id"]: r for r in self.overview()["lowest"]}
        self.assertIn(mid, rows)  # 25 tablets against a minimum of 1 box (30 tablets) is still below the minimum
        self.assertEqual((rows[mid]["units"], rows[mid]["tablets"], rows[mid]["loose_units"]), (0, 25, 25))
        self.assertEqual(rows[mid]["min_stock_tablets"], PACK)

    def test_boxes_and_loose_tablets_add_up_per_medicine(self):
        mid, _ = self.batch("BT3", 2, 5, min_stock=3)
        rows = {r["medicine_id"]: r for r in self.overview()["lowest"]}
        self.assertEqual((rows[mid]["units"], rows[mid]["loose_units"], rows[mid]["tablets"]), (2, 5, 2 * PACK + 5))

    def test_the_branch_list_counts_the_same_tablets(self):
        before = {b["id"]: b["active_stock_tablets"] for b in self.c.get("/api/branches", headers=self.h["admin"]).json()}
        self.batch("BT4", 1, 7)
        after = {b["id"]: b["active_stock_tablets"] for b in self.c.get("/api/branches", headers=self.h["admin"]).json()}
        self.assertEqual(after[self.branch] - before[self.branch], PACK + 7)


if __name__ == "__main__":
    unittest.main()
