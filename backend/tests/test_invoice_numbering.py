"""Invoice numbering: a failed checkout must not burn a sequence value (no gap in the invoice
numbers the tax authority sees), and concurrent checkouts never share a number. The year prefix and
rollover are pinned by test_clock_year_rollover.py; the unique constraint on invoice_number is the
last line of defence. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import threading
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_invnum_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'invnum.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def seq_of(invoice_number: str) -> int:
    return int(invoice_number.rsplit("-", 1)[1])


class InvoiceNumberingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            m = Medicine(name_en="Num Med", name_ar="دواء ترقيم", barcode="NUMMED1", purchase_price=10,
                         selling_price=25, min_stock=0, strips_per_box=2, tablets_per_strip=5)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="NUM-1", quantity=60,
                                 purchase_price=10, expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            cls.med_id = m.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        if self.c.get("/api/shifts/current", headers=self.h).json().get("shift") is None:
            r = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
            self.assertEqual(r.status_code, 200, r.text)

    def sell(self, paid=100000):
        return self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": paid,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})

    def test_failed_checkout_leaves_no_gap(self):
        r1 = self.sell()
        self.assertEqual(r1.status_code, 200, r1.text)
        # underpaid checkout is refused after the sequence would have been taken: it must roll back with the sale
        bad = self.sell(paid=0)
        self.assertEqual(bad.status_code, 400, bad.text)
        self.assertEqual(bad.json()["code"], "payment_insufficient")
        r2 = self.sell()
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(seq_of(r2.json()["invoice_number"]), seq_of(r1.json()["invoice_number"]) + 1)

    def test_concurrent_checkouts_get_distinct_numbers(self):
        out = []
        ts = [threading.Thread(target=lambda: out.append(self.sell())) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertTrue(all(r.status_code == 200 for r in out), [r.text for r in out])
        numbers = [r.json()["invoice_number"] for r in out]
        self.assertEqual(len(set(numbers)), len(numbers), numbers)


if __name__ == "__main__":
    unittest.main()
