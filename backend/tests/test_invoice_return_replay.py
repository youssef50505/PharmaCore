"""A retried invoice-linked return must answer the same document, not 422 (#1969 follow-up).

`create_return_invoice` called `_replay(db, key, None)` while the return it had written carried the invoice's
`sale_id`, and `_replay` refuses when the stored sale_id differs from the one in the request. So the second submit of
an identical body answered 422 `idempotency_key_reused` "used for a different return".

Measured on a clean database: new key + `sale_id` -> 200 (id 1); the same key and the same body -> 422. The counter
sees an error on a return that already went through, so the cashier enters it again under a new key and the customer
is refunded twice. The protection was there; the signal said the opposite, and that is what breaks it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_replay_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'replay.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InvoiceReturnReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="REPLAY MED", name_ar="دواء التكرار", barcode="REPLAY-1", purchase_price=60.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RP-1", quantity=50,
                                 purchase_price=60.0, selling_price=100.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, qty=2):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": qty}],
            "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def body(self, sale_id=None, qty=1):
        body = {"items": [{"medicine_id": self.med_id, "quantity": qty, "unit": "box"}],
                "refund_method": "cash", "reason": "customer came back"}
        if sale_id is not None:
            body["sale_id"] = sale_id
        return body

    def post(self, body, key):
        h = dict(self.h)
        h["Idempotency-Key"] = key
        return self.c.post("/api/returns", headers=h, json=body)

    def test_an_identical_invoice_return_replays_instead_of_422(self):
        sale_id = self.sale()
        first = self.post(self.body(sale_id), "replay-invoice-1")
        self.assertEqual(200, first.status_code, first.text)
        again = self.post(self.body(sale_id), "replay-invoice-1")
        self.assertEqual(200, again.status_code,
                         f"the retry must hand back the return it already wrote, not refuse it: {again.text}")
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(first.json()["refund_amount"], again.json()["refund_amount"])

    def test_a_standalone_return_still_replays(self):
        self.sale()
        first = self.post(self.body(), "replay-standalone-1")
        self.assertEqual(200, first.status_code, first.text)
        again = self.post(self.body(), "replay-standalone-1")
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"])

    def test_the_same_key_on_a_different_return_is_still_refused(self):
        sale_id = self.sale()
        self.assertEqual(200, self.post(self.body(sale_id, qty=1), "replay-different-1").status_code)
        other = self.post(self.body(sale_id, qty=2), "replay-different-1")
        self.assertEqual(422, other.status_code, other.text)
        self.assertEqual("idempotency_key_reused", other.json().get("code"), other.text)


if __name__ == "__main__":
    unittest.main()
