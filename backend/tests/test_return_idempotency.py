"""A retried return is not a second refund.

A dropped connection or a double-clicked submit must answer the first return, never refund the same units twice.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_idem_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'idem.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch  # noqa: E402
from app.models import Medicine, SaleReturn, StockMovement  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReturnIdempotencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls.med_id = db.query(Medicine).filter(Medicine.selling_price > 0, Medicine.controlled_class == "").order_by(Medicine.id).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})
        opened = cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 500})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, qty=3):
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": self.med_id, "quantity": qty}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def returns_count(self, sale_id=None):
        db = SessionLocal()
        try:
            q = db.query(SaleReturn)
            if sale_id is not None:
                q = q.filter(SaleReturn.sale_id == sale_id)
            return q.count()
        finally:
            db.close()

    def test_a_retried_return_on_an_invoice_refunds_once(self):
        sale = self.sale()
        body = {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "idempotency_key": "ret-1"}
        first = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h["admin"], json=body)
        self.assertEqual(200, first.status_code, first.text)
        again = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h["admin"], json=body)
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(first.json()["refund_amount"], again.json()["refund_amount"])
        self.assertEqual(1, self.returns_count(sale["id"]))

    def test_the_header_key_works_too(self):
        sale = self.sale()
        headers = {**self.h["admin"], "Idempotency-Key": "ret-header-1"}
        body = {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}]}
        first = self.c.post(f"/api/sales/{sale['id']}/returns", headers=headers, json=body)
        self.assertEqual(200, first.status_code, first.text)
        again = self.c.post(f"/api/sales/{sale['id']}/returns", headers=headers, json=body)
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(1, self.returns_count(sale["id"]))

    def test_the_same_key_on_another_invoice_is_refused(self):
        first_sale = self.sale()
        other_sale = self.sale()
        body = {"items": [{"sale_item_id": first_sale["items"][0]["id"], "quantity": 1}], "idempotency_key": "ret-2"}
        self.assertEqual(200, self.c.post(f"/api/sales/{first_sale['id']}/returns", headers=self.h["admin"], json=body).status_code)
        reused = self.c.post(f"/api/sales/{other_sale['id']}/returns", headers=self.h["admin"],
                             json={"items": [{"sale_item_id": other_sale["items"][0]["id"], "quantity": 1}], "idempotency_key": "ret-2"})
        self.assertEqual(422, reused.status_code, reused.text)
        self.assertEqual("idempotency_key_reused", reused.json()["code"])
        self.assertEqual(0, self.returns_count(other_sale["id"]))

    def test_a_retried_stand_alone_return_invoice_puts_the_stock_back_once(self):
        db = SessionLocal()
        try:
            before = db.query(StockMovement).filter(StockMovement.movement_type == "refund").count()
        finally:
            db.close()
        db = SessionLocal()
        try:
            batch_id = (db.query(MedicineBatch)
                        .filter(MedicineBatch.medicine_id == self.med_id, MedicineBatch.status == "active")
                        .order_by(MedicineBatch.expiry_date.asc()).first().id)
        finally:
            db.close()
        body = {"branch_id": 1, "refund_method": "cash", "idempotency_key": "ret-3",
                "items": [{"medicine_id": self.med_id, "quantity": 1, "batch_id": batch_id}]}
        first = self.c.post("/api/returns", headers=self.h["admin"], json=body)
        self.assertEqual(200, first.status_code, first.text)
        again = self.c.post("/api/returns", headers=self.h["admin"], json=body)
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"])
        db = SessionLocal()
        try:
            after = db.query(StockMovement).filter(StockMovement.movement_type == "refund").count()
        finally:
            db.close()
        self.assertEqual(before + 1, after)


if __name__ == "__main__":
    unittest.main()
