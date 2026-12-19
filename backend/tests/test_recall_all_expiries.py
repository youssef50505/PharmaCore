"""A recall names a lot number, so it must quarantine every batch carrying that number, not one batch (#1468).

One lot can sit on the shelf under two expiries: the same printed number from two deliveries, or a transfer that
landed with a different date. Recalling that lot must take all of them, or the units under the second expiry stay
on sale after the pharmacist has pulled the lot. This pins the recall to the lot number, across expiries, and
shows the neighbouring lot is untouched. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, Supplier, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class RecallAllExpiriesTests(_Base):
    locals().update(_INHERITED)

    def shelf(self, tag):
        """LOT-X1 on two expiries, plus LOT-X2 on a third: the neighbour must survive the recall of LOT-X1."""
        db = SessionLocal()
        try:
            branch = db.query(Branch).order_by(Branch.id).first().id
            sup = Supplier(name_en="S" + tag, name_ar="مورد", is_active=True)
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            ids = {}
            for lot, days, qty in (("LOT-X1", 120, 5), ("LOT-X1", 400, 7), ("LOT-X2", 250, 4)):
                b = MedicineBatch(medicine_id=m.id, branch_id=branch, supplier_id=sup.id, batch_number=lot,
                                  expiry_date=clock.today() + timedelta(days=days), quantity=qty, initial_quantity=qty,
                                  purchase_price=3, selling_price=6, status="active")
                db.add(b)
                db.flush()
                ids[f"{lot}/{days}"] = b.id
            db.commit()
            return m.id, ids, branch
        finally:
            db.close()

    def state(self, ids):
        db = SessionLocal()
        try:
            return {k: (db.get(MedicineBatch, i).status, db.get(MedicineBatch, i).quantity) for k, i in ids.items()}
        finally:
            db.close()

    def test_the_recall_of_a_lot_quarantines_every_expiry_of_it(self):
        med, ids, branch = self.shelf("RX1")
        recall = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "LOT-X1", "reason": "supplier notice"})
        self.assertEqual(recall.status_code, 200, recall.text)
        self.assertEqual(recall.json()["units_quarantined"], 12, recall.text)  # 5 + 7, both expiries
        after = self.state(ids)
        self.assertEqual(after["LOT-X1/120"], ("recalled", 5), after)
        self.assertEqual(after["LOT-X1/400"], ("recalled", 7), after)
        self.assertEqual(after["LOT-X2/250"], ("active", 4), after)  # a different lot is not touched

    def test_nothing_of_the_recalled_lot_is_sellable_on_either_expiry(self):
        med, ids, branch = self.shelf("RX2")
        self.assertEqual(self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": "LOT-X1", "reason": "supplier notice"}).status_code, 200)
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": branch, "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": branch, "items": [{"medicine_id": med, "quantity": 6}],
                                                         "payment_method": "cash", "amount_paid": 100000})
        # 4 units of LOT-X2 remain on the shelf: a sale of 6 cannot be filled from them
        self.assertEqual(sale.json().get("code"), "stock_insufficient", sale.text)
