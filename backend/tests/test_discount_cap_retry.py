"""A till that retries a sale after a dropped connection cannot get a bigger discount out of the retry.

The desktop counter replays a sale with the same idempotency key when the answer never arrived. The caps are
enforced when the sale is written, and a replay must answer the invoice already written - never a second sale,
and never a wider discount than the cap allows. This walks the cashier cap on the first write, an identical
replay, a replay whose discount was inflated after the fact, and a fresh key that asks for more than the cap.
Isolated temporary SQLite database."""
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

    def test_a_retry_answers_the_invoice_written_and_never_a_wider_discount(self):
        first = self._sale("cashier", 1.36, "till-key-1")  # exactly the cashier's 10%
        self.assertEqual(200, first.status_code, first.text)
        written = first.json()
        self.assertAlmostEqual(written["total_amount"], 12.24, places=2)
        self.assertEqual(1, self._sales_count())

        # the same sale sent again because the answer never arrived: the same invoice comes back, not a second one
        replay = self._sale("cashier", 1.36, "till-key-1")
        self.assertEqual(200, replay.status_code, replay.text)
        self.assertEqual(written["id"], replay.json()["id"])
        self.assertAlmostEqual(replay.json()["total_amount"], 12.24, places=2)
        self.assertEqual(1, self._sales_count(), "a retry never rings the basket twice")

        # a replay whose discount was inflated after the fact still answers the invoice that was written
        inflated = self._sale("cashier", 6.80, "till-key-1")
        self.assertEqual(200, inflated.status_code, inflated.text)
        self.assertEqual(written["id"], inflated.json()["id"])
        self.assertAlmostEqual(inflated.json()["total_amount"], 12.24, places=2,
                               msg="the retry cannot re-price the sale it already wrote")
        self.assertEqual(1, self._sales_count())

        # and the cap still holds on a fresh key
        over = self._sale("cashier", 6.80, "till-key-2")
        self.assertEqual(403, over.status_code, over.text)
        self.assertEqual("discount_cap_cashier", over.json().get("code"))
        self.assertEqual(1, self._sales_count(), "a refused sale writes nothing")


if __name__ == "__main__":
    unittest.main()
