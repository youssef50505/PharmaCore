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
from app.models import Medicine, OpeningBalance, PartyOpeningBalance, Shift, ShiftMember  # noqa: E402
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
            # the seed also itemises the customers' debt; an aggregate opening cannot overwrite an itemised one (409
            # opening_itemised), and this file records one opening to prove it does not read itself back
            db.query(PartyOpeningBalance).delete()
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
        before the write, the way every figure in a seeded shop has to be. The date read is the day after the purchase:
        a movement stamped on the opening day itself is after the opening, and the ledger adds it on top of the figure
        instead of inside it."""
        tomorrow = (clock.today() + timedelta(days=1)).isoformat()
        before = self.c.get(f"/api/ledger/stock-value?as_of={tomorrow}", headers=self.h)
        self.assertEqual(before.status_code, 200, before.text)
        self.assertEqual(before.json()["as_of"], tomorrow)

        added = self.c.post("/api/medicines/batches", headers=self.h, json={
            "medicine_id": self.med_id, "branch_id": 1, "batch_number": "SV-1", "quantity": 5,
            "purchase_price": 40.00, "selling_price": 100.00,
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat()})
        self.assertEqual(added.status_code, 200, added.text)

        after = self.c.get(f"/api/ledger/stock-value?as_of={tomorrow}", headers=self.h)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertAlmostEqual(float(after.json()["stock_value"]) - float(before.json()["stock_value"]), 200.00, places=2,
                               msg=f"before {before.json()} after {after.json()}")

    def test_a_date_before_the_stock_arrived_answers_zero(self):
        """The figure belongs to a date: before the first movement there is nothing on the shelf to state."""
        early = (clock.today() - timedelta(days=3650)).isoformat()
        r = self.c.get(f"/api/ledger/stock-value?as_of={early}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(float(r.json()["stock_value"]), 0.0, msg=r.text)

    def test_the_saved_opening_does_not_read_itself_back(self):
        """The figure the opening records cannot be computed from the opening that already exists.

        Record what the records say today as the opening, then put a purchase on the opening day itself. The figure the
        screen reads for that date has to stay the figure the movements before the date came to - if it grew with the
        opening, every save would write a bigger opening than the last one (#1720, #1516)."""
        today = clock.today().isoformat()
        base = self.c.get(f"/api/ledger/stock-value?as_of={today}", headers=self.h)
        self.assertEqual(base.status_code, 200, base.text)
        figure = float(base.json()["stock_value"])

        saved = self.c.put("/api/ledger/opening-balances", headers=self.h, json={
            "as_of": today, "cash": 0, "bank": 0, "inventory": 500.00, "payables": 0, "receivables": 0,
            "insurance_receivables": 0, "note": "records"})
        self.assertEqual(saved.status_code, 200, saved.text)

        added = self.c.post("/api/medicines/batches", headers=self.h, json={
            "medicine_id": self.med_id, "branch_id": 1, "batch_number": "SV-2", "quantity": 5,
            "purchase_price": 40.00, "selling_price": 100.00,
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat()})
        self.assertEqual(added.status_code, 200, added.text)

        after = self.c.get(f"/api/ledger/stock-value?as_of={today}", headers=self.h)
        self.assertEqual(after.status_code, 200, after.text)
        self.assertAlmostEqual(float(after.json()["stock_value"]), figure, places=2,
                               msg=f"the opening read itself back: {base.json()} -> {after.json()}")

        # and the ledger still carries the opening plus that day's purchase: the 200.00 was not dropped, it is counted
        # on top of the figure rather than inside it
        view = self.c.get("/api/ledger/opening-balances", headers=self.h)
        self.assertEqual(view.status_code, 200, view.text)
        review = view.json()["inventory_review"]
        self.assertAlmostEqual(float(review["records_before_opening"]), figure, places=2, msg=view.text)
        # the purchase on the opening day is counted on top of the figure, not inside it: the ledger carries the
        # opening plus every movement from the opening day on, measured here against the route itself so no seed
        # figure is asserted as an absolute
        moved = (float(self.c.get(f"/api/ledger/stock-value?as_of={(clock.today() + timedelta(days=1)).isoformat()}",
                                  headers=self.h).json()["stock_value"])
                 - float(self.c.get(f"/api/ledger/stock-value?as_of={today}", headers=self.h).json()["stock_value"]))
        self.assertGreaterEqual(moved, 200.00, "the batch added on the opening day is not in the movements")
        self.assertAlmostEqual(float(review["stock_value"]) - float(review["entered"]), moved, places=2, msg=view.text)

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
