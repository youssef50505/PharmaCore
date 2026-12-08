"""A stock adjustment answers to the owner's limits, the way a stock count already does (#1972, #1803).

Measured on 1170859c, as a pharmacist on /api/inventory/adjust:
  * adjustment_in of 200 units answered 200, moved account 1200 by +26,400.08 and 6900 by -26,400.08 - stock and
    income invented out of nothing, with no document and no approval;
  * adjustment_out of 10 units answered 200 and took 1,320.00 off the shelf the same way.

The limits are not new: stocktake_approval holds two owner-settable ones (value 500.00, percent 10) and the stock count
screen already refuses on them. This screen asks the same question with the same helper, and the owner is never held
back.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_adj1972_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'adj.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AnAdjustmentNeedsTheOwner(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        cls.h = {}
        for user, password in (("admin", "admin123"), ("pharmacist", "pharma123")):
            token = cls.c.post("/api/auth/login", json={"username": user, "password": password}).json()["access_token"]
            cls.h[user] = {"Authorization": f"Bearer {token}"}
        with SessionLocal() as db:
            med = db.query(Medicine).order_by(Medicine.id).first()
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id,
                                                   MedicineBatch.quantity > 0).first()
            cls.med, cls.batch = med.id, batch.id
            cls.branch = batch.branch_id
            cls.cost = Decimal(str(batch.purchase_price or 0))

    def adjust(self, user, movement_type, quantity):
        return self.c.post("/api/inventory/adjust", headers=self.h[user], json={
            "medicine_id": self.med, "branch_id": self.branch, "batch_id": self.batch,
            "movement_type": movement_type, "quantity": quantity, "reason": "probe"})

    def quantity(self):
        with SessionLocal() as db:
            return db.query(MedicineBatch).filter(MedicineBatch.id == self.batch).one().quantity

    def test_a_pharmacist_cannot_invent_stock_past_the_owner_limit(self):
        before = self.quantity()
        r = self.adjust("pharmacist", "adjustment_in", 200)
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("adjustment_needs_approval", r.json().get("code"))
        self.assertEqual(before, self.quantity(), "a refused adjustment still moved the shelf")

    def test_a_pharmacist_cannot_write_stock_off_past_the_owner_limit(self):
        before = self.quantity()
        r = self.adjust("pharmacist", "adjustment_out", 200)
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual(before, self.quantity())

    def test_a_small_adjustment_still_goes_through_for_a_pharmacist(self):
        # one box at cost is under the owner's 500.00 value limit, so the shelf correction a pharmacist does all day
        # keeps working without asking anyone
        self.assertLess(self.cost, Decimal("500"))
        before = self.quantity()
        r = self.adjust("pharmacist", "adjustment_in", 1)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(before + 1, self.quantity())

    def test_the_owner_is_never_held_back(self):
        before = self.quantity()
        r = self.adjust("admin", "adjustment_in", 200)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(before + 200, self.quantity())


if __name__ == "__main__":
    unittest.main()
