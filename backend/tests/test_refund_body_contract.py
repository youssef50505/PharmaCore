"""The body `POST /api/sales/{id}/refund` accepts: a reason, and nothing else (#2133).

That route refunds the whole invoice. It declared no body, so FastAPI took any body and threw it away: a caller
sending `items` or `amount` - a partial refund - got 200 and a whole-invoice refund, with both items restocked. 200
means "I did what you asked", and it did something else.

The guard has two edges and both are pinned here on the real route:

  * a body that asks for something this route cannot do (`items`, `amount`) is refused 422, by name, and the invoice
    is left untouched - the point is that the refusal happens before the money moves;
  * the calls that are real still work: no body refunds the whole invoice, and a `reason` is accepted and reaches the
    audit row (it used to be dropped, which is the same defect one step smaller).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refund_body_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch, Sale, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class RefundBodyContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="REFUND-BODY", name_ar="صنف", barcode="RB-01", purchase_price=40,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                           tax_treatment="shop", tax_reason_code="shop_default")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RB-B1", quantity=500,
                                 loose_units=0, initial_quantity=500, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _batch_qty(self):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.batch_number == "RB-B1").first().quantity
        finally:
            db.close()

    def _sell(self):
        before = self._batch_qty()
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        sale = body.get("sale", body)
        self.assertAlmostEqual(float(sale["total_amount"]), 114.00, places=2)
        item_id = sale["items"][0]["id"]
        self.assertEqual(self._batch_qty(), before - 1, "one box left the shelf on the sale")
        return sale["id"], item_id, before

    def _state(self, sale_id):
        db = SessionLocal()
        try:
            status = db.query(Sale.status).filter(Sale.id == sale_id).scalar()
            batch = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "RB-B1").first()
            return status, batch.quantity
        finally:
            db.close()

    def _details(self, sale_id):
        db = SessionLocal()
        try:
            rows = db.query(AuditLog).filter(AuditLog.action == "SALE_REFUNDED",
                                             AuditLog.entity_id == str(sale_id)).all()
            return " | ".join(r.details or "" for r in rows)
        finally:
            db.close()

    def test_a_partial_intent_body_is_refused_by_name_and_moves_nothing(self):
        sale_id, item_id, before = self._sell()
        self.assertEqual(self._state(sale_id), ("completed", before - 1))
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h,
                        json={"items": [{"sale_item_id": item_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 422, "a body this route cannot honour is a refusal, not a 200")
        self.assertIn("items", r.text, "the refusal has to name the field, or nobody finds the caller that sent it")
        self.assertEqual(self._state(sale_id), ("completed", before - 1),
                         "the invoice is untouched: no refund, no restock, no money moved")

    def test_an_amount_is_refused_by_name(self):
        sale_id, _, before = self._sell()
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h, json={"amount": 50})
        self.assertEqual(r.status_code, 422, "50 out of 114 is a partial refund, and this route cannot do one")
        self.assertIn("amount", r.text)
        self.assertEqual(self._state(sale_id), ("completed", before - 1))

    def test_the_reason_is_accepted_and_reaches_the_audit_row(self):
        sale_id, _, _before = self._sell()
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h,
                        json={"reason": "customer sent it back"})
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertEqual(self._state(sale_id)[0], "refunded")
        self.assertIn("customer sent it back", self._details(sale_id),
                      "a reason that is accepted and dropped is the same defect one step smaller")

    def test_no_body_still_refunds_the_whole_invoice(self):
        sale_id, _, before = self._sell()
        r = self.c.post(f"/api/sales/{sale_id}/refund", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text[:300])
        self.assertEqual(self._state(sale_id), ("refunded", before), "the goods are back on the shelf")


if __name__ == "__main__":
    unittest.main()
