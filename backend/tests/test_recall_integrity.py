"""Recall data-integrity invariants: opening or closing a recall never writes, rewrites or deletes StockMovement
rows and never changes quantities (quarantine is a status flip only); one lot number is quarantined across every
expiry; a partial supplier return from a recalled batch keeps the rest quarantined with an exact credit; release
frees exactly the units still quarantined and leaves batches returned or disposed in the meantime untouched.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, Supplier, clock  # noqa: E402
from app.models import BatchRecallItem, Branch, StockMovement, SupplierCreditNote  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


def movement_snapshot():
    """Every movement row as (id, batch_id, type, quantity_change): catches writes, rewrites and deletes."""
    db = SessionLocal()
    try:
        return sorted((m.id, m.batch_id, m.movement_type, m.quantity_change) for m in db.query(StockMovement).all())
    finally:
        db.close()


class RecallIntegrityTests(_Base):
    locals().update(_INHERITED)

    def lot(self, tag, lot="LOT-A", qtys=(6, 4), same_branch=False, second_expiry=None):
        """One medicine with the same lot in two branches (or twice in one branch when same_branch).
        Returns (medicine_id, [batch ids], branches, supplier_id)."""
        db = SessionLocal()
        try:
            br = [b.id for b in db.query(Branch).order_by(Branch.id).all()][:2]
            sup = Supplier(name_en="S" + tag, name_ar="مورد", is_active=True)
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=3, selling_price=6, min_stock=1)
            db.add_all([sup, m])
            db.flush()
            ids = []
            for i, q in enumerate(qtys):
                exp = clock.today() + timedelta(days=200 if (i == 0 or second_expiry is None) else second_expiry)
                mb = MedicineBatch(medicine_id=m.id, branch_id=br[0] if same_branch else br[i], supplier_id=sup.id, batch_number=lot,
                                   expiry_date=exp, quantity=q, initial_quantity=q, purchase_price=3, selling_price=6, status="active")
                db.add(mb)
                db.flush()
                ids.append(mb.id)
            db.commit()
            return m.id, ids, br, sup.id
        finally:
            db.close()

    def batch(self, bid):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, bid)
            return b.status, b.quantity
        finally:
            db.close()

    def open_recall(self, med, lot="LOT-A"):
        r = self.call("admin", "POST", "/api/recalls", {"medicine_id": med, "batch_number": lot, "reason": "supplier notice"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_open_and_close_never_touch_movements_or_quantities(self):
        med, ids, br, sup = self.lot("RI1", qtys=(6, 4))
        before = movement_snapshot()
        head = self.open_recall(med)
        self.assertEqual(movement_snapshot(), before)  # opening a recall writes no movement
        self.assertEqual([self.batch(i) for i in ids], [("recalled", 6), ("recalled", 4)])  # units kept, only the status flips
        c = self.call("admin", "POST", f"/api/recalls/{head['id']}/close", {"action": "release"})
        self.assertEqual((c.status_code, c.json()["units_released"]), (200, 10), c.text)
        self.assertEqual(movement_snapshot(), before)  # releasing writes no movement either
        self.assertEqual([self.batch(i) for i in ids], [("active", 6), ("active", 4)])
        k = self.open_recall(med, "lot-a")
        self.assertEqual(self.call("admin", "POST", f"/api/recalls/{k['id']}/close", {"action": "keep"}).status_code, 200)
        self.assertEqual(movement_snapshot(), before)  # keep-quarantined also writes nothing
        self.assertEqual([self.batch(i)[0] for i in ids], ["recalled", "recalled"])

    def test_one_lot_number_is_quarantined_across_every_expiry(self):
        med, ids, br, sup = self.lot("RI2", lot="RI2-LOT", qtys=(6, 4), same_branch=True, second_expiry=400)
        head = self.open_recall(med, "ri2-lot ")  # case and trailing whitespace are ignored
        self.assertEqual(head["units_quarantined"], 10)
        self.assertEqual([self.batch(i)[0] for i in ids], ["recalled", "recalled"])
        db = SessionLocal()
        try:
            self.assertEqual({i.batch_id for i in db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == head["id"])}, set(ids))
        finally:
            db.close()

    def test_partial_supplier_return_keeps_the_rest_quarantined_with_exact_credit(self):
        med, ids, br, sup = self.lot("RI3", qtys=(6, 4))
        head = self.open_recall(med)
        r = self.call("admin", "POST", f"/api/suppliers/{sup}/returns", {"batch_id": ids[0], "quantity": 4, "reason": "recall"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["amount"], r.json()["unapplied_credit"]), (12.0, 12.0))  # 4 units x 3 EGP cost
        self.assertEqual(self.batch(ids[0]), ("recalled", 2))  # the remainder stays quarantined
        db = SessionLocal()
        try:
            cn = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == ids[0]).one()
            self.assertEqual((cn.quantity, cn.amount), (4, 12.0))
            mv = db.query(StockMovement).filter(StockMovement.batch_id == ids[0], StockMovement.movement_type == "return_supplier").one()
            self.assertEqual(mv.quantity_change, -4)  # the supplier return writes exactly one movement
            item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == head["id"], BatchRecallItem.batch_id == ids[0]).one()
            self.assertEqual(item.quantity, 6)  # the recall record keeps the quantity at recall time
        finally:
            db.close()
        c = self.call("admin", "POST", f"/api/recalls/{head['id']}/close", {"action": "release"})
        self.assertEqual(c.json()["units_released"], 6)  # 2 left in the partial batch + 4 in the untouched one
        self.assertEqual([self.batch(i) for i in ids], [("active", 2), ("active", 4)])

    def test_release_leaves_batches_returned_in_the_meantime_untouched(self):
        med, ids, br, sup = self.lot("RI4", qtys=(6, 4))
        head = self.open_recall(med)
        r = self.call("admin", "POST", f"/api/suppliers/{sup}/returns", {"batch_id": ids[0], "quantity": 6, "reason": "recall"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.batch(ids[0]), ("returned", 0))
        c = self.call("admin", "POST", f"/api/recalls/{head['id']}/close", {"action": "release"})
        self.assertEqual(c.json()["units_released"], 4)
        self.assertEqual(self.batch(ids[0]), ("returned", 0))  # never resurrected
        self.assertEqual(self.batch(ids[1]), ("active", 4))
