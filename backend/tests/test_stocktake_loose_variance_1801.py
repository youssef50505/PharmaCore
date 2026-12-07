"""An opened box counted on the physical stocktake books a real variance, in both directions (#1801).

The tab sent boxes only, so a lot of 1 box + 7 loose tablets whose seven tablets were gone came back
"no variance" and the tablets stayed on the books. The endpoint has always accepted the loose count
(`physical_loose` / `expected_loose`, the same fields the scan count sends); these tests pin what it
does with them, because that is what the screen now relies on: the tablets move in the ledger, with a
value, and the stocktake line records what the counter actually counted. Isolated temporary SQLite
database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402

from app.models import StockMovement, StocktakeLine, StocktakeSession  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 20  # 2 strips of 10
BOX_COST = 30


class StocktakeLooseVarianceTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def mk(self, boxes=1, loose=0):
        """A medicine packed 20 to the box, with one batch holding `boxes` whole boxes and `loose` tablets."""
        type(self).n += 1
        med = self.call("admin", "POST", "/api/medicines", {
            "name_en": f"Loose Med {self.n}", "name_ar": f"دواء {self.n}", "barcode": f"LOOSE{self.n:04d}",
            "purchase_price": BOX_COST, "selling_price": 45, "strips_per_box": 2, "tablets_per_strip": 10}).json()
        raw = self.call("admin", "POST", "/api/medicines/batches", {
            "medicine_id": med["id"], "branch_id": self.branch_id, "batch_number": f"LOOSE-LOT-{self.n}",
            "expiry_date": (clock.today() + timedelta(days=300)).isoformat(), "quantity": boxes,
            "purchase_price": BOX_COST, "selling_price": 45})
        self.assertEqual(raw.status_code, 200, raw.text)
        batch_id = raw.json()["id"]
        if loose:
            db = SessionLocal()
            try:
                db.get(MedicineBatch, batch_id).loose_units = loose
                db.commit()
            finally:
                db.close()
        return med["id"], batch_id

    def row(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return b.quantity, b.loose_units or 0
        finally:
            db.close()

    def count(self, batch_id, boxes, loose, expected_loose=None):
        item = {"batch_id": batch_id, "physical_quantity": boxes, "physical_loose": loose}
        if expected_loose is not None:
            item["expected_loose"] = expected_loose
        return self.call("admin", "POST", "/api/inventory/stocktake", [item])

    def ledger(self, batch_id):
        db = SessionLocal()
        try:
            rows = (db.query(StockMovement)
                    .filter(StockMovement.batch_id == batch_id, StockMovement.movement_type == "stocktake")
                    .order_by(StockMovement.id).all())
            return [(m.quantity_change, m.units_per_box, float(m.unit_cost or 0)) for m in rows]
        finally:
            db.close()

    def line(self, batch_id):
        db = SessionLocal()
        try:
            ln = (db.query(StocktakeLine).filter(StocktakeLine.batch_id == batch_id)
                  .order_by(StocktakeLine.id.desc()).first())
            return (ln.counted_quantity, ln.counted_loose_units, ln.variance, ln.variance_loose_units)
        finally:
            db.close()

    def test_seven_tablets_missing_from_an_opened_box_is_a_variance(self):
        """1 box + 7 loose, the counter finds the box and no tablets: the seven tablets leave the ledger."""
        _med, batch = self.mk(boxes=1, loose=7)
        r = self.count(batch, 1, 0, expected_loose=7)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["adjusted_count"], 1, f"a lot whose tablets are gone is not a clean count: {body}")
        result = body["results"][0]
        self.assertEqual((result["variance"], result["variance_loose"], result["new_loose_units"]), (0, -7, 0), result)
        self.assertEqual(self.row(batch), (1, 0), "the box stays, the tablets are gone")
        self.assertEqual(self.ledger(batch), [(-7, PACK, BOX_COST)],
                         "the ledger carries the tablets, with the pack it was counted in")

    def test_tablets_found_on_the_shelf_come_in(self):
        """The same lot the other way: the box is opened and seven tablets are on the shelf."""
        _med, batch = self.mk(boxes=1, loose=0)
        r = self.count(batch, 1, 7, expected_loose=0)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["adjusted_count"], 1, r.text)
        self.assertEqual(self.row(batch), (1, 7))
        self.assertEqual(self.ledger(batch), [(7, PACK, BOX_COST)])

    def test_the_stocktake_line_records_the_tablets_that_were_counted(self):
        """The line used to copy the system's loose count into `counted_loose_units`: a number nobody counted."""
        _med, batch = self.mk(boxes=1, loose=7)
        self.assertEqual(self.count(batch, 1, 0, expected_loose=7).status_code, 200)
        counted_boxes, counted_loose, variance, variance_loose = self.line(batch)
        self.assertEqual((counted_boxes, counted_loose), (1, 0), "what the counter found, not what the system said")
        self.assertEqual((variance, variance_loose), (0, -7), "and the difference it booked")

    def test_the_session_carries_the_value_of_the_missing_tablets(self):
        """Seven tablets of a 20-tablet box at 30.00 a box: 10.50 leaves the stock value."""
        _med, batch = self.mk(boxes=1, loose=7)
        body = self.count(batch, 1, 0, expected_loose=7).json()
        db = SessionLocal()
        try:
            session = db.get(StocktakeSession, body["session_id"])
            self.assertAlmostEqual(float(session.variance_value), -10.5, places=2)
        finally:
            db.close()

    def test_a_blank_loose_field_still_means_not_counted(self):
        """A counter who counts boxes only must not silently zero the tablets of every opened box."""
        _med, batch = self.mk(boxes=1, loose=7)
        r = self.count(batch, 2, None)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.row(batch), (2, 7), "the tablets were not counted, so they are untouched")
