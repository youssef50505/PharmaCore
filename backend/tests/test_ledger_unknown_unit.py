"""A movement row the base-unit migration could not classify has an unknown unit.

#1204 moved every stored stock quantity to tablets and stamped `units_per_box` on each row it converted. A row it
could not classify keeps its stored number with `units_per_box` NULL, which means "legacy, not converted". The stock
ledger summed every row into its tablet columns anyway, so one legacy row whose number is in boxes was added to a
tablet total: a batch of 10 boxes of a 3x10 medicine plus one legacy row of 3 showed adjusted 3, closing 3 against
300 tablets on the shelf, a 297-tablet difference on the line the owner reads to spot shrinkage.

Those rows now stay out of the tablet columns and out of closing, and the report counts them instead of converting
them with today's pack. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class LedgerUnknownUnitTests(_Base):
    locals().update(_INHERITED)

    def build(self, tag, boxes=10, qty=3, stamped=None):
        """A 3x10 medicine (30 tablets a box) holding `boxes` boxes, plus one movement row.

        `stamped` None writes the row the way the migration leaves an unclassified one (units_per_box NULL);
        a number writes a converted row stamped with that many tablets per box.
        """
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=2,
                         selling_price=5, min_stock=1, strips_per_box=3, tablets_per_strip=10)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=tag, expiry_date=clock.today() + timedelta(days=300),
                              quantity=boxes, initial_quantity=boxes, purchase_price=2, selling_price=5, status="active")
            db.add(b)
            db.flush()
            mv = StockMovement(medicine_id=m.id, batch_id=b.id, branch_id=self.branch_id, movement_type="adjustment_in",
                               quantity_change=qty, units_per_box=stamped)
            db.add(mv)
            db.commit()
            return m.id, mv.id
        finally:
            db.close()

    def report(self, mid, **params):
        qs = "&".join(f"{k}={v}" for k, v in params.items())
        r = self.call("admin", "GET", f"/api/inventory/stock-ledger?medicine_id={mid}&{qs}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def row(self, mid, **params):
        body = self.report(mid, **params)
        rows = body["rows"]
        self.assertTrue(rows, body)
        return rows[0], body

    def test_a_legacy_box_row_is_not_added_to_the_tablet_totals(self):
        """#1230's repro: three boxes on the shelf must not read as a 297-tablet discrepancy."""
        mid, mv_id = self.build("UNK-1", boxes=10, qty=3, stamped=None)
        row, body = self.row(mid)
        self.assertEqual((row["adjusted"], row["closing"]), (0, 0))  # the row is not counted as tablets
        self.assertEqual(row["on_hand_now"], 300)                     # 10 boxes x 30 tablets
        self.assertNotEqual(row["difference"], 297)
        self.assertEqual(row["difference"], 300)                      # the shelf is unaccounted, and the count says why
        self.assertEqual(row["unknown_unit_rows"], 1)
        self.assertEqual(body["unknown_unit_rows"], 1)
        self.assertIn(mv_id, body["unknown_unit_row_ids"])

    def test_a_converted_row_still_lands_in_the_tablet_columns(self):
        mid, _ = self.build("UNK-2", boxes=10, qty=3, stamped=30)  # three tablets, posted and stamped
        row, body = self.row(mid)
        self.assertEqual((row["adjusted"], row["closing"]), (3, 3))
        self.assertEqual((row["on_hand_now"], row["difference"]), (300, 297))
        self.assertEqual(row["unknown_unit_rows"], 0)
        self.assertEqual(body["unknown_unit_rows"], 0)
        self.assertEqual(body["unknown_unit_row_ids"], [])

    def test_the_unknown_count_stops_at_the_period_end(self):
        mid, mv_id = self.build("UNK-3", boxes=2, qty=1, stamped=None)
        first = clock.today().replace(day=1)
        last_month = self.report(mid, date_from=(first - timedelta(days=30)).isoformat(), date_to=(first - timedelta(days=1)).isoformat())
        self.assertEqual(last_month["unknown_unit_rows"], 0)  # the legacy row is newer than that window
        self.assertEqual(last_month["unknown_unit_row_ids"], [])
        this_month = self.report(mid)
        self.assertEqual(this_month["unknown_unit_rows"], 1)
        self.assertEqual(this_month["unknown_unit_row_ids"], [mv_id])
