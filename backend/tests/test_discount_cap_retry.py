"""A till that retries a sale after a dropped connection cannot get a bigger discount out of the retry.

The desktop counter replays a sale with the same idempotency key when the answer never arrived. A key names one
request: the same body gets the invoice already written, and a body that asks for something else is refused with 422
and writes nothing. Answering the first document to a second, different request would hand the cashier an invoice he
did not ask for, with a discount the customer never agreed to, and he would print it and read its total out loud.
This walks the cashier cap on the first write, the identical replay that answers with the header, the inflated replay
that is refused, and a fresh key that asks for more than the cap. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_capretry_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'capretry.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class DiscountCapRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            med.strips_per_box, med.tablets_per_strip = 2, 5
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(200, opened.status_code, opened.text)

    def _sale(self, role: str, discount: float, key: str):
        return self.c.post("/api/sales", headers={**self.h[role], "Idempotency-Key": key}, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 13.60, "discount_amount": discount,
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "tablet"}],
        })

    def _sales_count(self) -> int:
        """How many sales this test's keys wrote: the seeded database already carries sales of its own."""
        db = SessionLocal()
        try:
            return db.query(Sale).filter(Sale.idempotency_key.in_(("till-key-1", "till-key-2"))).count()
        finally:
            db.close()

    def test_a_retry_with_a_different_body_is_refused_and_never_widens_the_discount(self):
        # نفس المفتاح بجسم مختلف = طلب مختلف، مش retry. الرد بمستند الطلب الأول معناه إن الكاشير يطبع مستند غير اللي
        # طلبه ويقول للعميل رقم غير اللي في الورقة. الـretry الحقيقي بيبعت نفس الجسم وبياخد 200 + Idempotent-Replayed.
        first = self._sale("cashier", 1.36, "till-key-1")  # exactly the cashier's 10%
        self.assertEqual(200, first.status_code, first.text)
        written = first.json()
        self.assertAlmostEqual(written["total_amount"], 12.24, places=2)
        self.assertEqual(1, self._sales_count())

        # the discount was raised to 20% after the answer was lost: a different request, refused, not replayed
        inflated = self._sale("cashier", 6.80, "till-key-1")
        self.assertEqual(422, inflated.status_code, inflated.text)
        self.assertEqual("idempotency_key_reused", inflated.json().get("code"))

        # the invoice on file keeps the discount it was written with: the wider one never lands anywhere
        db = SessionLocal()
        try:
            stored = db.query(Sale).filter(Sale.id == written["id"]).first()
            self.assertIsNotNone(stored)
            self.assertAlmostEqual(float(stored.discount_amount), 1.36, places=2)
            self.assertAlmostEqual(float(stored.total_amount), 12.24, places=2)
        finally:
            db.close()
        self.assertEqual(1, self._sales_count(), "a refused retry writes nothing")

        # and the cap still holds on a fresh key
        over = self._sale("cashier", 6.80, "till-key-2")
        self.assertEqual(403, over.status_code, over.text)
        self.assertEqual("discount_cap_cashier", over.json().get("code"))
        self.assertEqual(1, self._sales_count(), "a refused sale writes nothing")

    def test_the_same_key_with_the_same_body_replays_the_invoice_and_says_so(self):
        first = self._sale("cashier", 1.36, "till-key-1")
        self.assertEqual(200, first.status_code, first.text)

        # the same sale sent again because the answer never arrived: the same invoice comes back, not a second one,
        # and it says it is a replay so the counter knows it is looking at the document it already printed
        again = self._sale("cashier", 1.36, "till-key-1")
        self.assertEqual(200, again.status_code, again.text)
        self.assertEqual(first.json()["id"], again.json()["id"])
        self.assertAlmostEqual(again.json()["total_amount"], 12.24, places=2)
        self.assertEqual("true", again.headers.get("Idempotent-Replayed"))
        self.assertEqual(1, self._sales_count(), "a retry never rings the basket twice")


if __name__ == "__main__":
    unittest.main()
