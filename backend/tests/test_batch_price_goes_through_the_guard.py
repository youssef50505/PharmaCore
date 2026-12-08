"""A batch's selling price is a selling price, and it answers to the same guard (#2385).

Measured on main before this change, as a pharmacist: a lot added at 400.00 on a medicine priced 68.00 was accepted
with 200, the lot carried 400.00, `medicine_price_history` stayed empty - and under `pricing_policy=batch_price` the
till charged 400.00 for it. The same endpoint that corrects a batch's expiry accepted a `selling_price` with a valid
expiry, answered 200 `{"changed": false}` and left the price alone: a field that is read and dropped.

The limit is the field's, not the route's: adding a lot, correcting one, receiving a purchase and importing a file all
reach the same function.
"""
import datetime as dt
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_batchprice_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'batchprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class BatchPriceGoesThroughTheGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med_ids = {}
            for barcode in ("BATCH-A", "BATCH-B", "BATCH-C", "BATCH-D"):
                med = Medicine(name_en=f"BATCH {barcode}", name_ar="دواء", barcode=barcode, purchase_price=40.0,
                               selling_price=68.0, official_price=68.0, min_stock=0)
                db.add(med)
                db.flush()
                cls.med_ids[barcode] = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {role: cls._login(role) for role in ("admin", "pharmacist")}
        r = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text
        cls.expiry = (dt.date.today() + dt.timedelta(days=300)).isoformat()

    @classmethod
    def _login(cls, role):
        password = {"admin": "admin123", "pharmacist": "pharma123"}[role]
        r = cls.c.post("/api/auth/login", json={"username": role, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def add(self, role, barcode, price, approve=False, number="L-1"):
        body = {"medicine_id": self.med_ids[barcode], "branch_id": 1, "batch_number": number,
                "expiry_date": self.expiry, "quantity": 5, "purchase_price": 40.0, "selling_price": price,
                "approve_price_change": approve}
        return self.c.post("/api/medicines/batches", headers=self.h[role], json=body)

    def lots(self, barcode):
        """Read from the database, not from the response."""
        db = SessionLocal()
        try:
            med_id = self.med_ids[barcode]
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id).all()
            hist = (db.query(MedicinePriceHistory)
                    .filter(MedicinePriceHistory.medicine_id == med_id,
                            MedicinePriceHistory.field == "batch_selling_price").all())
            return [(b.batch_number, float(b.selling_price)) for b in rows], \
                   [(float(h.old_value), float(h.new_value), h.source) for h in hist]
        finally:
            db.close()

    def test_a_pharmacist_cannot_add_a_lot_at_plus_488_percent(self):
        r = self.add("pharmacist", "BATCH-A", 400.0)
        self.assertEqual(422, r.status_code, r.text)
        self.assertEqual("price_change_needs_approval", r.json().get("code"), r.text)
        lots, hist = self.lots("BATCH-A")
        self.assertEqual([], lots, "a refused lot must not be created")
        self.assertEqual([], hist)

    def test_a_pharmacist_cannot_flip_the_approval_on_a_lot(self):
        r = self.add("pharmacist", "BATCH-B", 400.0, approve=True)
        self.assertEqual(403, r.status_code, r.text)
        self.assertEqual("price_change_needs_owner", r.json().get("code"), r.text)
        lots, hist = self.lots("BATCH-B")
        self.assertEqual([], lots)
        self.assertEqual([], hist)

    def test_the_owner_can_add_it_and_the_move_is_recorded(self):
        r = self.add("admin", "BATCH-C", 400.0, approve=True)
        self.assertEqual(200, r.status_code, r.text)
        lots, hist = self.lots("BATCH-C")
        self.assertEqual([("L-1", 400.0)], lots)
        self.assertEqual([(68.0, 400.0, "batch")], hist, f"the lot price must be recorded with its origin: {hist}")

    def test_a_small_lot_price_still_goes_through(self):
        r = self.add("pharmacist", "BATCH-D", 70.0)
        self.assertEqual(200, r.status_code, r.text)
        lots, hist = self.lots("BATCH-D")
        self.assertEqual([("L-1", 70.0)], lots)
        self.assertEqual([(68.0, 70.0, "batch")], hist)

    def test_correcting_a_batch_price_is_not_silently_dropped(self):
        """The field used to be accepted with a valid expiry and ignored: 200 {"changed": false}, price untouched."""
        r = self.add("pharmacist", "BATCH-D", 70.0, number="L-2")
        self.assertEqual(200, r.status_code, r.text)
        batch_id = r.json()["id"]
        body = {"expiry_date": self.expiry, "selling_price": 1000.0}
        refused = self.c.patch(f"/api/medicines/batches/{batch_id}", headers=self.h["pharmacist"], json=body)
        self.assertEqual(422, refused.status_code, refused.text)
        self.assertEqual("price_change_needs_approval", refused.json().get("code"))
        db = SessionLocal()
        try:
            self.assertEqual(70.0, float(db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).one().selling_price))
        finally:
            db.close()

        body["approve_price_change"] = True
        moved = self.c.patch(f"/api/medicines/batches/{batch_id}", headers=self.h["admin"], json=body)
        self.assertEqual(200, moved.status_code, moved.text)
        self.assertTrue(moved.json()["price_changed"], moved.json())
        self.assertEqual(1000.0, moved.json()["selling_price"])


if __name__ == "__main__":
    unittest.main()
