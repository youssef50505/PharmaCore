"""A sale replayed from its old body key says so in the answer.

`Sale.idempotency_key` is the till's older way of saying "this is a retry": the key travels inside the body. It still
works, and older tills still send it. What it does not do is tell the client that the answer is a replay - the cashier
gets a 200 with an invoice number and cannot tell it apart from a new sale, which is how one press becomes two printed
receipts. The header that says it (`Idempotent-Replayed`) is set by the idempotency middleware, and a body key never
reaches the middleware, so the sale route has to say it itself.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sale_replay_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 's.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

REPLAYED = "Idempotent-Replayed"


class SaleBodyKeyReplayHeaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branch_id = db.query(Branch.id).order_by(Branch.id).first()[0]
            med = db.query(Medicine).first()
            batch = (db.query(MedicineBatch)
                     .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.quantity > 0).first())
            if batch is None:
                batch = MedicineBatch(medicine_id=med.id, branch_id=branch_id, batch_number="REPLAY-B1",
                                      quantity=900, loose_units=0, initial_quantity=900,
                                      purchase_price=float(med.purchase_price or 1),
                                      expiry_date=clock.today() + timedelta(days=400), status="active")
                db.add(batch)
            batch.branch_id = branch_id
            batch.quantity = max(batch.quantity or 0, 900)
            db.commit()
            cls.branch_id = branch_id
            cls.medicine_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": "Bearer " + token}
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch_id, "opening_cash": 500})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale(self, key, quantity=1, header_key=None):
        headers = dict(self.h)
        if header_key:
            headers["Idempotency-Key"] = header_key
        body = {"branch_id": self.branch_id,
                "items": [{"medicine_id": self.medicine_id, "quantity": quantity}],
                "payment_method": "cash", "amount_paid": 100000}
        if key:
            body["idempotency_key"] = key
        return self.c.post("/api/sales", headers=headers, json=body)

    def count(self):
        with SessionLocal() as db:
            return db.query(Sale).count()

    def test_a_body_key_replay_says_that_it_is_a_replay(self):
        before = self.count()
        first = self.sale("body-key-replay")
        self.assertEqual(first.status_code, 200, first.text)
        again = self.sale("body-key-replay")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["id"], first.json()["id"], "a retry has to answer with the same invoice")
        self.assertEqual(again.headers.get(REPLAYED), "true",
                         f"the second answer is a replay and has to say so; headers were {dict(again.headers)}")
        self.assertEqual(self.count() - before, 1, "one press, one sale")

    def test_a_header_key_replay_still_says_that_it_is_a_replay(self):
        before = self.count()
        first = self.sale(None, header_key="header-key-replay")
        self.assertEqual(first.status_code, 200, first.text)
        again = self.sale(None, header_key="header-key-replay")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["id"], first.json()["id"])
        self.assertEqual(again.headers.get(REPLAYED), "true")
        self.assertEqual(self.count() - before, 1)

    def test_a_body_key_with_another_cart_is_refused_not_replayed(self):
        before = self.count()
        self.assertEqual(self.sale("body-key-cart", quantity=1).status_code, 200)
        other = self.sale("body-key-cart", quantity=3)
        self.assertEqual(other.status_code, 422, other.text)
        self.assertEqual(other.json().get("code"), "idempotency_key_reused", other.text)
        self.assertIsNone(other.headers.get(REPLAYED), "a refusal is not a replay")
        self.assertEqual(self.count() - before, 1, "the second cart must not become a sale")


if __name__ == "__main__":
    unittest.main()
