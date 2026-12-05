"""Stock valuation and reorder suggestions must count the loose tablets of an opened box.

A batch's stock is its whole boxes PLUS loose tablets (the codebase's own rule: _expiry_cost and
available_tablets both include them). The overview valuation and the reorder availability used only
MedicineBatch.quantity: a loose-only batch (quantity 0) was invisible, loose tablets added nothing to
the cost/retail value, and a medicine whose stock sits in opened boxes looked understocked and got a
spurious reorder suggestion. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class LooseValuationTests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode, batches, min_stock=0, strips=1, tablets=10, cost=100, sell=150):
        """batches: list of (quantity, loose_units). One box = strips x tablets tablets, cost/sell per box."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=cost, selling_price=sell, min_stock=min_stock,
                         strips_per_box=strips, tablets_per_strip=tablets)
            db.add(m)
            db.flush()
            for i, (qty, loose) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{barcode}-B{i}",
                                     expiry_date=clock.today() + timedelta(days=300),
                                     quantity=qty, loose_units=loose, initial_quantity=max(qty, 1),
                                     purchase_price=cost, selling_price=sell, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def overview(self):
        r = self.call("admin", "GET", "/api/inventory/overview")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def valuation_delta(self, before):
        after = self.overview()["valuation"]
        return {k: round(after[k] - before[k], 2) for k in ("total_active_units", "total_batches", "cost_value", "retail_value")}

    def test_loose_tablets_count_in_the_valuation(self):
        before = self.overview()["valuation"]
        # 2 whole boxes + 7 loose tablets (10 a box) at 100 cost / 150 retail, plus a loose-only batch with 5 more
        self.make_med("LOOSE-VAL", [(2, 7), (0, 5)])
        delta = self.valuation_delta(before)
        self.assertEqual(delta["total_batches"], 2)  # the loose-only batch is stock on hand too
        self.assertEqual(delta["total_active_units"], 3)  # 2 boxes + 12 loose tablets = 3.2 boxes, whole boxes down
        self.assertEqual(delta["cost_value"], 320.0)  # 2 x 100 + 1.2 x 100
        self.assertEqual(delta["retail_value"], 480.0)  # 2 x 150 + 1.2 x 150

    def test_the_valuation_says_its_count_is_a_box_equivalent(self):
        """The card counts whole boxes plus the fraction of an opened box, so the number is a box
        equivalent; the response names that unit so the screen can label it from the API."""
        self.make_med("LOOSE-UNIT", [(1, 5)])  # 1 whole box + half a box
        val = self.overview()["valuation"]
        self.assertEqual(val["total_active_units_unit"], "box_equivalent")
        self.assertIsInstance(val["total_active_units"], int)

    def test_loose_share_landing_on_a_whole_box_is_not_dropped(self):
        # 7 + 3 loose of 10 = exactly one box: naive per-row float division sums to
        # 0.9999999999999999 and a plain int() would drop the unit
        before = self.overview()["valuation"]
        self.make_med("LOOSE-EDGE", [(0, 7), (0, 3)])
        delta = self.valuation_delta(before)
        self.assertEqual(delta["total_active_units"], 1)
        self.assertEqual(delta["cost_value"], 100.0)
        # reorder boundary: 2 boxes + the same exact-box loose share = 3 against a minimum of 2
        mid = self.make_med("LOOSE-EDGE2", [(2, 7), (0, 3)], min_stock=2)
        sug = next((x for x in self.overview()["reorder_suggestions"] if x["medicine_id"] == mid), None)
        self.assertIsNone(sug, "3 box-equivalents against a minimum of 2 is not understocked")

    def test_loose_tablets_count_for_reorder_availability(self):
        # 2 boxes + 5 loose (10 a box) = 2.5 box-equivalents against a minimum of 2: not understocked
        mid = self.make_med("LOOSE-RO", [(2, 5)], min_stock=2)
        sug = next((x for x in self.overview()["reorder_suggestions"] if x["medicine_id"] == mid), None)
        self.assertIsNone(sug, "2 boxes + 5 loose tablets cover a minimum of 2 boxes; suggesting an order overbuys")
        # control: same medicine with the boxes only IS understocked (2 <= 2)
        mid2 = self.make_med("LOOSE-RO2", [(2, 0)], min_stock=2)
        sug2 = next((x for x in self.overview()["reorder_suggestions"] if x["medicine_id"] == mid2), None)
        self.assertIsNotNone(sug2)
        self.assertEqual(sug2["available_quantity"], 2)
