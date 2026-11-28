"""Stock actions found by id (batch, purchase order) stay inside the caller's own branch.
The router-level guard only sees a branch_id in the query or body, so the object's branch is checked too."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stockscope_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'stockscope.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, PurchaseOrder, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StockBranchScope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.maadi = db.query(User).filter(User.username == "inventory").first().branch_id
            cls.main = db.query(User).filter(User.username == "admin").first().branch_id
            b = db.query(MedicineBatch).filter(MedicineBatch.branch_id == cls.main, MedicineBatch.quantity > 5).first()
            cls.main_batch, cls.med, cls.qty = b.id, b.medicine_id, b.quantity
            sup = db.query(Supplier.id).first()[0]
            po = PurchaseOrder(po_number="PO-SCOPE-1", supplier_id=sup, branch_id=cls.main, status="pending",
                               total_amount=0.0, paid_amount=0.0, order_date=clock.today())
            db.add(po)
            db.flush()
            cls.po = po.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in {"admin": ("admin", "admin123"), "inventory": ("inventory", "inv123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def qty_now(self):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch.quantity).filter(MedicineBatch.id == self.main_batch).scalar()
        finally:
            db.close()

    def test_staff_cannot_touch_other_branch_batch(self):
        h = self.h["inventory"]
        before = self.qty_now()
        body = {"medicine_id": self.med, "batch_id": self.main_batch, "branch_id": self.maadi,
                "movement_type": "adjustment_out", "quantity": 1}
        self.assertEqual(self.c.post("/api/inventory/adjust", headers=h, json=body).status_code, 403)
        r = self.c.post("/api/inventory/stocktake", headers=h, json=[{"batch_id": self.main_batch, "physical_quantity": 0}])
        self.assertEqual(r.status_code, 403)
        r = self.c.post(f"/api/expirations/{self.main_batch}/action?action=dispose", headers=h)
        self.assertEqual(r.status_code, 404)  # another branch's batch is invisible to staff
        self.assertEqual(self.qty_now(), before)

    def test_staff_cannot_receive_or_cancel_other_branch_po(self):
        h = self.h["inventory"]
        self.assertEqual(self.c.post(f"/api/purchases/{self.po}/cancel", headers=h).status_code, 403)
        item = {"item_id": 1, "quantity_received": 1, "batch_number": "X1",
                "expiry_date": (clock.today() + timedelta(days=300)).isoformat()}
        self.assertEqual(self.c.post(f"/api/purchases/{self.po}/receive", headers=h, json={"items": [item]}).status_code, 403)

    def test_adjust_batch_must_match_medicine_and_branch(self):
        h = self.h["admin"]
        base = {"batch_id": self.main_batch, "movement_type": "adjustment_out", "quantity": 1}
        before = self.qty_now()
        r = self.c.post("/api/inventory/adjust", headers=h, json={**base, "medicine_id": self.med, "branch_id": self.maadi})
        self.assertEqual(r.status_code, 400, r.text)
        r = self.c.post("/api/inventory/adjust", headers=h, json={**base, "medicine_id": self.med + 9999, "branch_id": self.main})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(self.qty_now(), before)
        r = self.c.post("/api/inventory/adjust", headers=h, json={**base, "medicine_id": self.med, "branch_id": self.main})
        self.assertEqual(r.status_code, 200, r.text)

    def test_stocktake_unknown_batch_is_reported(self):
        r = self.c.post("/api/inventory/stocktake", headers=self.h["admin"], json=[{"batch_id": 999999, "physical_quantity": 1}])
        self.assertEqual(r.status_code, 404, r.text)


if __name__ == "__main__":
    unittest.main()
