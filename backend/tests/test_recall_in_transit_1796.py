"""A recall sheet counts the units of the lot that are in transit, not only the ones on a shelf.

Issue #1796: a lot of 5 boxes in branch 1 with 2 shipped to branch 2 and not yet received read as `units_quarantined 3`
and `units_held_now 3` with a single row - "3 and complete" - while the transfer was still `in_transit`. The pharmacy
reads that sheet to report to the supplier, so a lot's units on the road have to be on it, with the transfer number.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recall_transit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

from app.models import Branch, Medicine, MedicineBatch, StockTransfer, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

PER_BOX = 20


class RecallInTransitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            brs = db.query(Branch).order_by(Branch.id).all()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            med = Medicine(name_en="Transit Med", name_ar="دواء في الطريق", barcode="TRN-1", category="x",
                           dosage_form="Tablet", purchase_price=10.0, selling_price=20.0, min_stock=0,
                           strips_per_box=2, tablets_per_strip=10, active_ingredient="x", strength="1mg")
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=brs[0].id, supplier_id=sup.id, batch_number="TRN-LOT",
                                  expiry_date=clock.today() + timedelta(days=300), quantity=3, initial_quantity=5,
                                  purchase_price=10.0, selling_price=20.0, status="active")
            db.add(batch)
            db.flush()
            # two boxes shipped to the second branch and not received: they left this shelf and are on nobody's
            db.add(StockTransfer(transfer_number="TR-1796-1", from_branch_id=brs[0].id, to_branch_id=brs[1].id,
                                 medicine_id=med.id, from_batch_id=batch.id, batch_number="TRN-LOT",
                                 expiry_date=batch.expiry_date, quantity=2, unit="box", status="in_transit"))
            db.commit()
            cls.med_id, cls.branch_id, cls.to_branch_id = med.id, brs[0].id, brs[1].id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login",
                                                         json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_sheet_lists_the_units_on_the_road(self):
        opened = self.c.post("/api/recalls", headers=self.h,
                             json={"medicine_id": self.med_id, "batch_number": "TRN-LOT", "reason": "defect"})
        self.assertEqual(opened.status_code, 200, opened.text)
        detail = self.c.get(f"/api/recalls/{opened.json()['id']}", headers=self.h).json()
        self.assertEqual(detail["units_held_now"], 3, f"three are still on the shelf: {detail}")
        rows = detail.get("in_transit") or []
        self.assertEqual(len(rows), 1, f"the shipment to the second branch must be a row of its own: {detail}")
        self.assertEqual(rows[0]["to_branch_id"], self.to_branch_id)
        self.assertEqual(rows[0]["transfer_numbers"], ["TR-1796-1"], "the row has to name the transfer")
        self.assertEqual((rows[0]["boxes"], rows[0]["loose"]), (2, 0), f"two boxes are on the way: {rows[0]}")
        self.assertEqual(detail["units_in_transit"]["tablets"], 2 * PER_BOX)
        self.assertEqual(detail["units_accounted_now"]["boxes"], 5,
                         f"the lot is answerable for 3 on the shelf plus 2 on the road: {detail.get('units_accounted_now')}")
