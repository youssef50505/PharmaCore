"""The recall screen after part of a box comes back into a quarantined lot.

The sales lane's probe: a lot of 10 boxes, a recall opened with 8 boxes left, the batch disposed, then a customer
brings back two strips (20 tablets) off a two-box sale. Physically the lot holds 8 boxes in quarantine plus a sibling
quarantine row with 20 loose tablets. The screen read 28 units quarantined (the 20 tablets added to a box count) and
0 held now (loose tablets invisible), wrong in both directions on a compliance screen. Isolated temporary SQLite
database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_recallloose_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'recallloose.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import BatchRecallItem, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

STRIPS = 3
STRIP_TABS = 10
TPB = STRIPS * STRIP_TABS


class RecallLooseUnits(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # Deliberate: this is a medicine, and medicine is exempt in Egypt (VAT Art. 22). Stated here instead of
            # inheriting the column default, so the file keeps measuring loose-unit arithmetic and not VAT.
            med = Medicine(name_en="REC-LOOSE", name_ar="REC-LOOSE", barcode="REC-LOOSE",
                           purchase_price=5, selling_price=30, min_stock=0, tax_treatment="exempt",
                           strips_per_box=STRIPS, tablets_per_strip=STRIP_TABS)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="REC-LOT", quantity=10,
                                  initial_quantity=10, purchase_price=5, selling_price=30,
                                  expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(batch)
            db.commit()
            cls.med_id, cls.batch_id = med.id, batch.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_partial_return_into_a_disposed_quarantined_lot_counts_tablets_as_tablets(self):
        sale = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 2}],
        })
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id, sale_item_id = sale.json()["id"], sale.json()["items"][0]["id"]

        rec = self.c.post("/api/recalls", headers=self.h, json={
            "medicine_id": self.med_id, "batch_number": "REC-LOT", "reason": "supplier notice"})
        self.assertEqual(rec.status_code, 200, rec.text)
        recall_id = rec.json()["id"]
        self.assertEqual(rec.json()["units_quarantined"], 8, "eight boxes were left on the shelf")

        # the lot is disposed while the recall is open: nothing sellable is left on that batch
        disp = self.c.post(f"/api/expirations/{self.batch_id}/action?action=dispose&reason=recalled%20lot%20destroyed",
                           headers=self.h)
        self.assertEqual(disp.status_code, 200, disp.text)

        back = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale_item_id, "quantity": 2, "unit": "strip"}], "reason": "customer"})
        self.assertEqual(back.status_code, 200, back.text)
        self.assertEqual(float(back.json()["refund_amount"]), 20.00)

        shown = self.c.get(f"/api/recalls/{recall_id}", headers=self.h)
        self.assertEqual(shown.status_code, 200, shown.text)
        body = shown.json()
        self.assertEqual(body["units_quarantined"], 8, "twenty tablets must not be added to a box count")
        self.assertEqual(body["loose_quarantined"], 2 * STRIP_TABS,
                         "the two strips are twenty loose tablets in quarantine")

        # what is physically in quarantine now: no whole boxes (the rest was disposed), the 20 tablets are there
        self.assertEqual(body["units_held_now"], 0, body)
        self.assertEqual(body["loose_held_now"], 2 * STRIP_TABS,
                         "loose tablets are stock in quarantine and must be counted")

        # and the item rows keep the two figures apart
        db = SessionLocal()
        try:
            rows = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall_id).all()
            self.assertEqual(sum(r.quantity for r in rows), 8)
            self.assertEqual(sum(r.loose_units or 0 for r in rows), 2 * STRIP_TABS)
        finally:
            db.close()

        # the list endpoint says the same as the detail
        page = self.c.get("/api/recalls?limit=50", headers=self.h)
        self.assertEqual(page.status_code, 200, page.text)
        row = [r for r in page.json() if r["id"] == recall_id][0]
        self.assertEqual((row["units_quarantined"], row["loose_quarantined"]), (8, 2 * STRIP_TABS), row)
        self.assertEqual((row["units_held_now"], row["loose_held_now"]), (0, 2 * STRIP_TABS), row)


if __name__ == "__main__":
    unittest.main()
