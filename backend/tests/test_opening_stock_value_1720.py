"""What the item records say the shelf costs, shown beside the opening figure - and the opening figure left alone (#1720).

`GET /api/ledger/stock-value?as_of=` answers what the batch rows say the shelf was worth at cost on a date: the same
rows the balance sheet compares `1200` against (#2078), so the opening screen and the sheet cannot be reading two
different things. This endpoint reads and never writes. The figure the owner saves stays the owner's: a shop that has
recorded no items yet states its opening figure, and a shop whose records say something else is shown the difference
rather than having its figure replaced.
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
from app.models import Medicine, MedicineBatch, OpeningBalance, PartyOpeningBalance, Shift, ShiftMember, StockMovement  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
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
            # no stated opening of its own: this file records openings to prove they are kept, and the seed's own
            # opening would be a second version in front of them
            db.query(OpeningBalance).delete()
            # the seed itemises the customers' debt; an aggregate opening cannot overwrite an itemised one (409
            # opening_itemised)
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

    def figure(self, as_of):
        r = self.c.get(f"/api/ledger/stock-value?as_of={as_of}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def put_opening(self, **body):
        payload = {"as_of": clock.today().isoformat(), "cash": 0, "bank": 0, "inventory": 0, "payables": 0,
                   "receivables": 0, "insurance_receivables": 0, "note": ""}
        payload.update(body)
        return self.c.put("/api/ledger/opening-balances", headers=self.h, json=payload)

    # ---- the source of the figure: the batch rows, at cost -----------------------------------------------------

    def test_the_records_answer_with_their_own_value_on_the_date(self):
        """A batch typed onto the shelf moves the figure by exactly what it is worth, from the day it exists.

        Read for tomorrow, add 5 boxes at 40.00 through the add-batch route the issue names, read for tomorrow again:
        the figure moves by 200.00 and by nothing else. The date read is the day after the purchase because a row that
        did not exist on a date is not part of that date's shelf."""
        tomorrow = (clock.today() + timedelta(days=1)).isoformat()
        before = self.figure(tomorrow)
        self.assertEqual(before["as_of"], tomorrow)

        added = self.c.post("/api/medicines/batches", headers=self.h, json={
            "medicine_id": self.med_id, "branch_id": 1, "batch_number": "SV-1", "quantity": 5,
            "purchase_price": 40.00, "selling_price": 100.00,
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat()})
        self.assertEqual(added.status_code, 200, added.text)

        after = self.figure(tomorrow)
        self.assertAlmostEqual(float(after["stock_value"]) - float(before["stock_value"]), 200.00, places=2,
                               msg=f"before {before} after {after}")
        self.assertEqual(after["batch_rows"], before["batch_rows"] + 1)
        self.assertGreaterEqual(float(after["stock_value"]), 0.0, "a shelf valued at cost is never negative")

    def test_a_batch_row_with_no_movement_is_in_the_figure(self):
        """The figure is the batch rows, not the movements (#2078).

        A row holding stock with no movement behind it - a restore that lost the movements, a hand-fix in SQL - is
        goods the books paid for. The movements alone cannot see it, and reading them instead would answer a different
        question: in this shop the movements sum to a negative number while the shelf is worth real money."""
        today = clock.today().isoformat()
        db = SessionLocal()
        try:
            before = ledger.shelf_cost_value(db)
            db.add(MedicineBatch(medicine_id=self.med_id, branch_id=1, batch_number="SV-NOMOVE", quantity=5,
                                 loose_units=0, initial_quantity=5, purchase_price=40.00, selling_price=100.00,
                                 expiry_date=date.today() + timedelta(days=400)))
            db.commit()
            after_rows = ledger.shelf_cost_value(db)
            movements = ledger.stock_value_detail(db, clock.today())["value"]
        finally:
            db.close()

        self.assertAlmostEqual(float(after_rows) - float(before), 200.00, places=2)
        self.assertAlmostEqual(float(self.figure(today)["stock_value"]), float(after_rows), places=2,
                               msg="the endpoint has to answer the batch rows, the figure the sheet compares 1200 to")
        self.assertNotAlmostEqual(float(after_rows), float(movements), places=2,
                                  msg="the movements sum is a different question and this shop proves it")

    def test_a_batch_with_no_purchase_price_is_named(self):
        """Stock with no cost on its row is carried at nothing, and the answer says so instead of looking complete."""
        before = self.figure(clock.today().isoformat())
        db = SessionLocal()
        try:
            db.add(MedicineBatch(medicine_id=self.med_id, branch_id=1, batch_number="SV-FREE", quantity=7,
                                 loose_units=0, initial_quantity=7, purchase_price=0.0, selling_price=100.00,
                                 expiry_date=date.today() + timedelta(days=400)))
            db.commit()
        finally:
            db.close()
        after = self.figure(clock.today().isoformat())
        self.assertEqual(after["unvalued_batches"], before["unvalued_batches"] + 1, after)
        self.assertAlmostEqual(float(after["stock_value"]), float(before["stock_value"]), places=2, msg=after)

    def test_a_date_before_any_record_has_nothing_to_compare(self):
        """Before the shop recorded any item there is no figure: 0.00 would be a shelf nobody ever counted."""
        early = (clock.today() - timedelta(days=3650)).isoformat()
        answer = self.figure(early)
        self.assertEqual(float(answer["stock_value"]), 0.0, msg=answer)
        self.assertFalse(answer["has_records"], answer)
        self.assertEqual(answer["batch_rows"], 0, answer)

    def test_a_past_date_is_not_offered_as_that_dates_shelf(self):
        """The rows carry today's quantities, so an earlier date cannot be answered and must say so (#1720).

        Offering a past date's figure would be today's shelf under an old date: an owner correcting an opening to it
        would add the period's movements on top of a figure that already held them."""
        yesterday = (clock.today() - timedelta(days=1)).isoformat()
        answer = self.figure(yesterday)
        self.assertFalse(answer["comparable"], answer)
        self.assertFalse(self.figure((clock.today() + timedelta(days=30)).isoformat())["comparable"],
                         "a future date is not a comparison either: its rows hold today's quantities")
        self.assertTrue(self.figure(clock.today().isoformat())["comparable"])

    def test_a_future_date_counts_the_rows_that_exist(self):
        """A date after today holds every row there is: the same answer the balance sheet gives for the shelf."""
        db = SessionLocal()
        try:
            shelf = ledger.shelf_cost_value(db)
        finally:
            db.close()
        later = self.figure((clock.today() + timedelta(days=30)).isoformat())
        self.assertTrue(later["has_records"], later)
        self.assertAlmostEqual(float(later["stock_value"]), float(shelf), places=2, msg=later)

    # ---- the figure the owner saves is the owner's --------------------------------------------------------------

    def test_a_stated_opening_is_kept_and_the_records_are_shown_beside_it(self):
        """A figure the records do not explain is kept, not replaced and not erased (#1720).

        A shop opening its books states what the shelf is worth before it has item records. Saving 2,000.00 has to
        leave 2,000.00 on the books while the screen shows what the records say - if the save wrote the records'
        figure instead, the owner's assets and equity would drop by the whole amount with nothing on screen saying so.
        """
        saved = self.put_opening(inventory=2000.00, cash=500.00)
        self.assertEqual(saved.status_code, 200, saved.text)
        view = saved.json()
        self.assertTrue(view["recorded"], view)
        self.assertAlmostEqual(float(view["inventory"]), 2000.00, places=2, msg=view)

        again = self.c.get("/api/ledger/opening-balances", headers=self.h)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertAlmostEqual(float(again.json()["inventory"]), 2000.00, places=2, msg=again.text)

    def test_the_trial_balance_carries_the_figure_the_owner_saved(self):
        """`1200` in the report, not the sentence on the screen, is where the saved figure has to land.

        The report is read for the day after the opening, so the opening is carried forward into it as the balance the
        account starts from. The assertion is the move between two saves: the account has to move by exactly the
        difference between them, whatever else the seeded shop carries."""
        day = (clock.today() + timedelta(days=1)).isoformat()

        def carried():
            tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h)
            self.assertEqual(tb.status_code, 200, tb.text)
            row = next((r for r in tb.json()["accounts"] if r["code"] == "1200"), None)
            self.assertIsNotNone(row, tb.text)
            return float(row["opening_balance"])

        self.assertEqual(self.put_opening(inventory=100.00).status_code, 200)
        before = carried()
        self.assertEqual(self.put_opening(inventory=1500.00).status_code, 200)
        after = carried()
        self.assertAlmostEqual(after - before, 1400.00, places=2,
                               msg=f"the saved opening did not reach the report: {before} -> {after}")

    def test_the_stock_value_is_the_owners_to_read(self):
        """The books are the owner's: a cashier is refused rather than shown the shop's stock value."""
        r = self.c.post("/api/auth/login", json={"username": "cashier", "password": "cash123"})
        self.assertEqual(r.status_code, 200, r.text)
        h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        denied = self.c.get(f"/api/ledger/stock-value?as_of={clock.today().isoformat()}", headers=h)
        self.assertEqual(denied.status_code, 403, denied.text)
        self.assertEqual(denied.json()["code"], "report_owner_only", denied.text)

    # ---- last: this one empties the movements, so it runs after the reads above ----------------------------------

    def test_z_a_saved_opening_survives_with_no_movements_at_all(self):
        """The case that made the first attempt wrong: an opening with nothing in the movements before it.

        No movement exists, so a figure derived from the movements is 0.00. The owner's 2,000.00 has to survive that
        untouched - and the endpoint still reports that there is nothing to compare, rather than a shelf worth zero."""
        db = SessionLocal()
        try:
            db.query(StockMovement).delete()
            db.commit()
        finally:
            db.close()
        saved = self.put_opening(inventory=2000.00, cash=0)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertAlmostEqual(float(saved.json()["inventory"]), 2000.00, places=2, msg=saved.text)

        answer = self.figure(clock.today().isoformat())
        self.assertGreater(answer["batch_rows"], 0, answer)
        self.assertGreater(float(answer["stock_value"]), 0.0, answer)

        again = self.c.get("/api/ledger/opening-balances", headers=self.h)
        self.assertAlmostEqual(float(again.json()["inventory"]), 2000.00, places=2, msg=again.text)


if __name__ == "__main__":
    unittest.main()
