"""A stock count that can see and clear the loose tablets of an opened box.

A batch whose boxes are all opened holds quantity 0 and loose_units > 0. Before this, the count listed only batches with
quantity > 0, stored one number compared against quantity, and applied it to quantity alone: a shelf counted at zero
recorded zero variance while the system kept five tablets, and there was no way through the count to say they are gone.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, StockMovement, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

PACK = 20  # 2 strips of 10: one box is 20 tablets, so 5 loose tablets is a quarter of a box


class CountLooseTabletTests(_Base):
    locals().update(_INHERITED)

    def setUp(self):
        super().setUp()
        db = SessionLocal()
        try:
            self.mine = db.query(User).filter(User.username == "pharmacist").first().branch_id
        finally:
            db.close()

    def setting(self, value, pct):
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"stocktake_approval_value": str(value), "stocktake_approval_pct": str(pct)}})
        self.assertEqual(r.status_code, 200, r.text)

    def med(self, tag, boxes, loose, cost=3):
        """One batch of a medicine packed PACK tablets to a box, holding `boxes` boxes plus `loose` loose tablets."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=cost,
                         selling_price=cost * 2, min_stock=1, strips_per_box=2, tablets_per_strip=10)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.mine, batch_number="L-" + tag, expiry_date=clock.today() + timedelta(days=100),
                              quantity=boxes, initial_quantity=boxes, loose_units=loose, purchase_price=cost, selling_price=cost * 2, status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def batch(self, bid):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, bid)
            return b.quantity, b.loose_units
        finally:
            db.close()

    def open(self, role="admin"):
        r = self.call(role, "POST", "/api/inventory/counts", {"branch_id": self.mine})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def scan(self, role, cid, barcode, **kw):
        return self.call(role, "POST", f"/api/inventory/counts/{cid}/scan", {"barcode": barcode, **kw})

    def test_an_opened_box_is_counted_in_tablets_and_the_count_clears_it(self):
        """Counted 3 tablets where the system held 5: applying must leave 3 loose tablets, not 5."""
        b = self.med("LT1", 0, 5)
        cid = self.open()
        r = self.scan("admin", cid, "LT1", quantity=0, loose_quantity=3, mode="set")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["counted_loose_quantity"], r.json()["system_at_scan_loose"]), (3, 5))
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        self.assertEqual((d["variance_units"], d["variance_loose_units"]), (0, -2))
        self.assertEqual((d["unit"], d["loose_unit"]), ("box", "tablet"))
        a = self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply")
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(self.batch(b), (0, 3))
        db = SessionLocal()
        try:
            moves = db.query(StockMovement).filter(StockMovement.batch_id == b, StockMovement.movement_type == "stocktake").all()
            self.assertEqual([(m.quantity_change, m.units_per_box) for m in moves], [(-2, PACK)])
        finally:
            db.close()

    def test_the_variance_value_prices_the_loose_tablets_too(self):
        """Five loose tablets missing at 3.00 a box of 20 is 0.75, not 0.00: the opened box is stock and it is money."""
        b = self.med("LT9", 0, 5, cost=3)
        cid = self.open()
        r = self.scan("admin", cid, "LT9", quantity=0, loose_quantity=0, mode="set")
        self.assertEqual(r.status_code, 200, r.text)
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        row = next(x for x in d["rows"] if x["batch_id"] == b)
        self.assertEqual((row["variance"], row["variance_loose"]), (0, -5))
        self.assertAlmostEqual(row["variance_value"], -0.75, places=2)

    def test_a_loose_only_batch_is_offered_as_left_to_count(self):
        """A batch with no whole boxes and 5 loose tablets is stock on the shelf: the count must list it as uncounted."""
        cid = self.open()
        before = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()["uncounted_batches"]
        b = self.med("LT2", 0, 5)
        d = self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()
        self.assertEqual(d["uncounted_batches"], before + 1)  # the loose-only batch is stock left to count
        self.scan("admin", cid, "LT2", quantity=0, loose_quantity=5, mode="set")
        self.assertEqual(self.call("admin", "GET", f"/api/inventory/counts/{cid}").json()["uncounted_batches"], before)
        self.assertEqual(self.batch(b), (0, 5))

    def test_a_count_that_does_not_mention_tablets_leaves_them_alone(self):
        """Older callers send boxes only: the loose tablets are not zeroed out behind their back."""
        from app.modules.inventory import stock_service
        from app.schemas import StocktakeItemIn

        b = self.med("LT3", 4, 7)
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.username == "admin").first()
            stock_service.apply_stocktake([StocktakeItemIn(batch_id=b, physical_quantity=3, expected_quantity=4, reason="boxes only")], db, user)
        finally:
            db.close()
        self.assertEqual(self.batch(b), (3, 7))

    def test_tablets_count_against_the_owner_approval_limit(self):
        """One box worth of tablets is a box worth of value: a pharmacist clearing it over the limit needs the owner."""
        self.setting(1, 10)  # 1 EGP limit, 10%: a 3 EGP box is over on both counts
        b = self.med("LT4", 0, PACK)
        cid = self.open("pharmacist")
        self.scan("pharmacist", cid, "LT4", quantity=0, loose_quantity=0, mode="set")
        r = self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply").json()
        self.assertEqual((r["status"], r["needs_approval"]), ("awaiting_approval", True))
        self.assertEqual(self.batch(b), (0, PACK))
