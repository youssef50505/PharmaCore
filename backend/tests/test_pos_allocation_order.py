"""POS allocation locks medicines in canonical (medicine_id, unit) order while the invoice keeps the
payload line order. FEFO allocation row-locks every batch of each medicine it touches; on the LAN
multi-worker server two invoices listing the same medicines in different orders would lock the same
rows in opposite order and deadlock on PostgreSQL. The race needs two PostgreSQL workers, so what is
locked in here is the observable contract: same FEFO deductions, invoice lines in payload order.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posalloc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'posalloc.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class PosAllocationOrder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.meds = []
            for name in ("ALO-ONE", "ALO-TWO"):
                m = Medicine(name_en=name, name_ar=name, barcode=name, purchase_price=5, selling_price=10, min_stock=0)
                db.add(m)
                db.flush()
                for no, days in (("LATE", 300), ("EARLY", 30)):  # inserted out of expiry order on purpose
                    db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number=f"{name}-{no}", quantity=5,
                                         purchase_price=5, selling_price=10,
                                         expiry_date=clock.today() + timedelta(days=days), status="active"))
                cls.meds.append(m.id)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_invoice_lines_keep_payload_order_and_fefo_holds(self):
        low, high = self.meds  # created in id order; the invoice lists them high id first
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": high, "quantity": 2}, {"medicine_id": low, "quantity": 2}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        got = [i["medicine_id"] for i in r.json()["items"]]
        self.assertEqual(got, [high, low], "invoice lines must stay in the order the cashier typed them")
        # FEFO: the earliest-expiry batch of each medicine gave the 2 boxes
        db = SessionLocal()
        try:
            for mid in (low, high):
                left = {b.batch_number: b.quantity for b in db.query(MedicineBatch).filter_by(medicine_id=mid)}
                self.assertEqual(left, {f"{'ALO-ONE' if mid == low else 'ALO-TWO'}-LATE": 5,
                                        f"{'ALO-ONE' if mid == low else 'ALO-TWO'}-EARLY": 3}, left)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
