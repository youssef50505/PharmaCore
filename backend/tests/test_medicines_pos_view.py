"""The selling view of the catalogue: `view=pos` leaves the per-batch list out and changes nothing else.

`batches` was 28.9% of the payload the till downloads before its first scan, and the selling screen never
reads it - it sells a medicine and the server picks the batch. Dropping it is only safe if every other
field, including the stock figures that are computed from those same batches, comes back identical, and if
the default view still carries the batches the returns screen needs. That is what this file pins.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posview_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posview.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class MedicinesPosView(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.is_active == True).first()  # noqa: E712
            for number, qty in (("B-OLD", 6), ("B-NEW", 4)):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=number, quantity=qty,
                                     expiry_date=date(2029, 1, 1), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def page(self, **params):
        q = {"branch_id": 1, "limit": 50, "offset": 0, **params}
        r = self.c.get("/api/medicines", params=q, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_default_view_still_carries_the_batches_the_returns_screen_needs(self):
        rows = self.page()
        self.assertTrue(rows, "the seeded catalogue is empty")
        self.assertIn("batches", rows[0])
        self.assertTrue([r for r in rows if r.get("batches")], "no row carried a batch; the fixture did not set one up")

    def test_pos_view_leaves_the_batch_list_out(self):
        rows = self.page(view="pos")
        self.assertTrue(rows)
        for row in rows:
            self.assertNotIn("batches", row)

    def test_pos_view_changes_nothing_but_the_batch_list(self):
        full = {r["id"]: r for r in self.page()}
        lean = {r["id"]: r for r in self.page(view="pos")}
        self.assertEqual(set(full), set(lean), "the two views returned different rows")
        for mid, row in lean.items():
            expected = dict(full[mid])
            expected.pop("batches", None)
            self.assertEqual(row, expected, f"medicine {mid} differs beyond the batch list")

    def test_stock_figures_are_still_computed_from_the_batches(self):
        for row in self.page(view="pos"):
            self.assertIn("available_quantity", row)
            self.assertIsInstance(row["available_quantity"], (int, float))
            self.assertIn("nearest_expiry", row)


if __name__ == "__main__":
    unittest.main()
