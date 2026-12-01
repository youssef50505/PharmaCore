"""The medicines page must see the loose tablets of opened boxes.

serialize_medicine's sellable set, available_quantity and is_low_stock (and the two SQL twins behind
the low-stock list filter and the low-stock export) looked only at whole boxes: a medicine whose stock
sits in opened boxes showed no nearest batch, was flagged low and listed as understocked while its
loose tablets sell normally through FEFO. The comparison is done in whole tablets on both sides so a
boundary (2 boxes + 7 loose vs a minimum of 2) is exact. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class MedLooseAvailabilityTests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode, batches, min_stock=0, strips=1, tablets=10):
        """batches: list of (quantity, loose_units, days_to_expiry)."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=15, min_stock=min_stock,
                         strips_per_box=strips, tablets_per_strip=tablets)
            db.add(m)
            db.flush()
            for i, (qty, loose, days) in enumerate(batches):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{barcode}-B{i}",
                                     expiry_date=clock.today() + timedelta(days=days),
                                     quantity=qty, loose_units=loose, initial_quantity=max(qty, 1),
                                     purchase_price=10, selling_price=15, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def list_row(self, barcode, **params):
        q = "&".join([f"search={barcode}"] + [f"{k}={v}" for k, v in params.items()])
        r = self.call("admin", "GET", f"/api/medicines?{q}")
        self.assertEqual(r.status_code, 200, r.text)
        rows = r.json()["items"] if isinstance(r.json(), dict) else r.json()
        return next((x for x in rows if x["barcode"] == barcode), None)

    def test_loose_only_batch_is_visible_and_not_low(self):
        # no whole boxes, 7 loose tablets: sellable through FEFO, so it has a nearest batch and is not "low"
        mid = self.make_med("MLOOSE-ONLY", [(0, 7, 300)], min_stock=0)
        row = self.list_row("MLOOSE-ONLY")
        self.assertIsNotNone(row)
        self.assertEqual(row["available_quantity"], 0)  # 7 tablets is 0 whole boxes
        self.assertEqual(row["available_tablets"], 7)
        self.assertIsNotNone(row["nearest_expiry"])  # the loose-only batch is a sellable batch
        self.assertFalse(row["is_low_stock"])  # 7 tablets > a minimum of 0

    def test_loose_share_tips_the_box_count_and_low_flag(self):
        # 2 boxes + 7 loose against a minimum of 2: 27 tablets > 20, not low (was: 2 boxes <= 2, low)
        mid = self.make_med("MLOOSE-FLAG", [(2, 7, 300)], min_stock=2)
        row = self.list_row("MLOOSE-FLAG")
        self.assertFalse(row["is_low_stock"])
        self.assertEqual(row["available_quantity"], 2)  # 27 tablets = 2.7 boxes, whole boxes down
        # the same medicine without the loose share IS low
        mid2 = self.make_med("MLOOSE-FLAG2", [(2, 0, 300)], min_stock=2)
        row2 = self.list_row("MLOOSE-FLAG2")
        self.assertTrue(row2["is_low_stock"])

    def test_low_stock_filter_agrees_with_the_flag(self):
        mid = self.make_med("MLOOSE-FLT", [(2, 7, 300)], min_stock=2)  # not low (27 > 20 tablets)
        mid2 = self.make_med("MLOOSE-FLT2", [(2, 0, 300)], min_stock=2)  # low (20 <= 20)
        in_low = self.list_row("MLOOSE-FLT", low_stock_only="true")
        self.assertIsNone(in_low, "a medicine kept above its minimum by loose tablets is not understocked")
        in_low2 = self.list_row("MLOOSE-FLT2", low_stock_only="true")
        self.assertIsNotNone(in_low2)
