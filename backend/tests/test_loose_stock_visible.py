"""An opened box's loose tablets are stock, so the screens that decide must see them.

A batch whose boxes are all opened holds quantity 0 and loose_units > 0. The expiry-discount suggestions filtered
`MedicineBatch.quantity > 0`, so a batch with five loose tablets and three weeks to expiry was never offered a
discount, and the clinical alternatives summed `b.quantity` only, so a branch holding an opened box reported the
medicine as out of stock and the alternatives modal disabled the card - a substitute that is on the shelf read as
unavailable. Both now count loose tablets, each number with its own unit. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class LooseStockVisibleTests(_Base):
    locals().update(_INHERITED)

    def med(self, tag, batches, ingredient="Paracetamol", strength="500mg"):
        """batches: [(quantity, loose_units, days_to_expiry)] on a 3x10 medicine."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=5, selling_price=10, min_stock=1, strips_per_box=3, tablets_per_strip=10,
                         active_ingredient=ingredient, strength=strength)
            db.add(m)
            db.flush()
            ids = []
            for i, (q, loose, days) in enumerate(batches):
                b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{tag}-{i}",
                                  expiry_date=clock.today() + timedelta(days=days), quantity=q, loose_units=loose,
                                  initial_quantity=max(q, 1), purchase_price=5, selling_price=10, status="active")
                db.add(b)
                db.flush()
                ids.append(b.id)
            db.commit()
            return m.id, ids
        finally:
            db.close()

    def discount_rows(self, med, days=90):
        r = self.call("admin", "GET", f"/api/inventory/expiry-discounts?days={days}")
        self.assertEqual(r.status_code, 200, r.text)
        return [x for x in r.json()["rows"] if x["medicine_id"] == med]

    def test_a_loose_only_batch_is_offered_a_discount(self):
        """Five tablets in an opened box, three weeks to expiry, no sales: at risk, so the owner is asked to discount."""
        med, ids = self.med("LSV-1", [(0, 5, 20)])
        rows = self.discount_rows(med)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["quantity"], row["unit"]), (0, "box"))
        self.assertEqual((row["loose_units"], row["loose_unit"]), (5, "tablet"))
        self.assertEqual(row["units_at_risk_unit"], "box_equivalent")
        self.assertGreater(row["units_at_risk"], 0)  # 5 tablets of a 30-tablet box, never 0
        self.assertAlmostEqual(row["units_at_risk"], 0.167, places=3)
        self.assertGreater(row["suggested_discount_pct"], 0)

    def test_a_whole_box_batch_still_reads_in_boxes(self):
        med, _ = self.med("LSV-2", [(6, 0, 20)])
        row = self.discount_rows(med)[0]
        self.assertEqual((row["quantity"], row["loose_units"], row["units_at_risk"]), (6, 0, 6.0))

    def test_an_opened_box_makes_the_alternative_available(self):
        """The source is in stock; the substitute holds only an opened box, which is stock the counter can hand over."""
        src, _ = self.med("LSV-SRC", [(4, 0, 300)], ingredient="Amoxicillin", strength="500mg")
        alt, _ = self.med("LSV-ALT", [(0, 5, 300)], ingredient="Amoxicillin", strength="500mg")
        r = self.call("admin", "GET", f"/api/clinical/alternatives/{src}?branch_id={self.branch_id}")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        found = [a for group in ("exact_generics", "therapeutic_peers") for a in body[group] if a["id"] == alt]
        self.assertTrue(found, "the opened-box substitute is missing from the alternatives")
        self.assertEqual(found[0]["available_boxes"], 0)
        self.assertEqual(found[0]["available_loose_units"], 5)
