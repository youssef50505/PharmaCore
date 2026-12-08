"""A key names one request: the invoice route answers the return it wrote, and refuses another body under it (#2360).

`create_return` compared a reused key on its `sale_id` alone, so the same key with a different body answered 200 with
the earlier document. Measured on a clean database: a return of one box answered 200 `id 1 refund 100.00`; the same
key asking for two boxes answered 200 `id 1 refund 100.00` again. The request asked for 200.00 and the counter was told
it succeeded, so nobody enters it again under a new key - and if they do, the customer is paid twice.

The invoice-less route was fixed the same way in #2355; this is the second route.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sale_return_replay_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'replay.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleReturn  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SaleReturnReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="REPLAY MED", name_ar="دواء التكرار", barcode="REPLAY-2", purchase_price=60.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RP-2", quantity=50,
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

    def sale(self, qty=3):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": qty}],
            "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, sale, body, key):
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers={**self.h, "Idempotency-Key": key}, json=body)

    def body(self, sale, quantity):
        return {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": quantity}], "reason": "customer came back"}

    def returns_written(self, sale):
        db = SessionLocal()
        try:
            return db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count()
        finally:
            db.close()

    def test_the_same_body_under_the_same_key_answers_the_return_it_wrote(self):
        """The healthy case: a retry hands back the first document instead of refunding again."""
        sale = self.sale()
        first = self.post(sale, self.body(sale, 1), "sale-replay-1")
        self.assertEqual(200, first.status_code, first.text)
        again = self.post(sale, self.body(sale, 1), "sale-replay-1")
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertEqual(first.json()["refund_amount"], again.json()["refund_amount"])
        self.assertEqual(1, self.returns_written(sale), "a replayed key must not write a second return")

    def test_another_body_under_the_same_key_is_refused(self):
        """The smallest case it must catch: one box written, two boxes asked for under the same key."""
        sale = self.sale()
        self.assertEqual(200, self.post(sale, self.body(sale, 1), "sale-replay-2").status_code)
        other = self.post(sale, self.body(sale, 2), "sale-replay-2")
        self.assertEqual(422, other.status_code, other.text)
        self.assertEqual("idempotency_key_reused", other.json().get("code"), other.text)
        self.assertEqual(1, self.returns_written(sale), "the refused body must not write a return")

    def test_a_new_key_for_another_line_still_goes_through(self):
        """The guard is on the key, not on the invoice: a second, deliberate return is not refused."""
        sale = self.sale()
        first = self.post(sale, self.body(sale, 1), "sale-replay-3a")
        self.assertEqual(200, first.status_code, first.text)
        second = self.post(sale, self.body(sale, 1), "sale-replay-3b")
        self.assertEqual(200, second.status_code, second.text)
        self.assertNotEqual(first.json()["id"], second.json()["id"])
        self.assertEqual(2, self.returns_written(sale))


if __name__ == "__main__":
    unittest.main()
