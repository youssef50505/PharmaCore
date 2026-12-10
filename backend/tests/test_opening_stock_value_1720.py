"""The opening stock figure is read from the stock records, not typed beside them (#1720, rule 1 of #1516).

`GET /api/ledger/stock-value?as_of=` answers what the records state the shelf was worth on that date, so the opening
screen can fill the figure in and show the difference when a saved figure and the records disagree. Read-only: this
file pins the read, and the guard that refuses a figure the records do not explain lands separately.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stockvalue_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sv.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, OpeningBalance, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OpeningStockValueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # no stated opening: this file reads the value of the movements themselves, and a stated figure would put
            # its own opening share in front of them (the seeded shop has one)
            db.query(OpeningBalance).delete()
            med = Medicine(name_en="SV-BOX", name_ar="صندوق", barcode="SV1", purchase_price=40.00,
                           selling_price=100.00, min_stock=0, strips_per_box=10, tablets_per_strip=10)
            db.add(med)
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_the_records_answer_with_their_own_value_on_the_date(self):
        """A batch typed onto the shelf moves the records' own figure by exactly what it is worth.

        Read before, add 5 boxes at 40.00 through the add-batch route the issue names, read after: the figure has to
        move by 200.00 and by nothing else. The demo seed's own shelf is not asserted as a number here - it is read
        before the write, the way every figure in a seeded shop has to be."""
        today = clock.today().isoformat()
        before = self.c.get(f"/api/ledger/stock-value?as_of={today}", headers=self.h)
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(before.json()["as_of"], today)

        added = self.c.post("/api/medicines/batches", headers=self.h, json={
            "medicine_id": self.med_id, "branch_id": 1, "batch_number": "SV-1", "quantity": 5,
            "purchase_price": 40.00, "selling_price": 100.00,
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat()})
        self.assertEqual(added.status_code, 200, added.text)

        after = self.c.get(f"/api/ledger/stock-value?as_of={today}", headers=self.h)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertAlmostEqual(float(after.json()["stock_value"]) - float(before.json()["stock_value"]), 200.00, places=2,
                               msg=f"before {before.json()} after {after.json()}")

    def test_a_date_before_the_stock_arrived_answers_zero(self):
        """The figure belongs to a date: before the first movement there is nothing on the shelf to state."""
        early = (clock.today() - timedelta(days=3650)).isoformat()
        r = self.c.get(f"/api/ledger/stock-value?as_of={early}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["stock_value"]), 0.0, msg=r.text)

    def test_the_stock_value_is_the_owners_to_read(self):
        """The books are the owner's: a cashier is refused rather than shown the shop's stock value."""
        r = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(r.status_code, 200, r.text)
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        denied = self.c.get(f"/api/ledger/stock-value?as_of={clock.today().isoformat()}", headers=h)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["code"], "report_owner_only", denied.text)


if __name__ == "__main__":
    unittest.main()
