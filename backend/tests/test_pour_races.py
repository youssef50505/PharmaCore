"""Two workers pouring the same lot at once: the loser's receive or return must not 500.

_pour and the return paths find-or-create the destination batch. Against one Postgres with several workers, two
transactions can both find no row and both insert; the unique active-lot index lets one through and refuses the
other at flush time. The loser must recover into the winner's row instead of failing the whole operation. These
tests replay that interleave deterministically: the loser's first flush is answered by a winner committing first
and the database refusing the duplicate, exactly where Postgres raises it. Isolated temporary SQLite database.

(The recall-item insert behind the same paths needs no such guard: the destination batch's row lock, or the
unique-index block on its insert, serializes the two workers before either queries the recall items, so the
second one always sees the first's committed row.)"""
import sys
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402

from app.models import StockTransferLine  # noqa: E402
from app.modules.inventory import transit_service  # noqa: E402
from app.modules.pos import returns_service  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


def _line(number, expiry, cost=100.0, sell=150.0):
    ln = StockTransferLine()
    ln.batch_number = number
    ln.expiry_date = expiry
    ln.manufacture_date = None
    ln.supplier_id = None
    ln.purchase_price = cost
    ln.selling_price = sell
    return ln


def _unique_violation(constraint):
    return IntegrityError("INSERT ...", {}, Exception(f"UNIQUE constraint failed: {constraint}"))


class PourRaceTests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=100, selling_price=150, min_stock=0, strips_per_box=1, tablets_per_strip=10)
            db.add(m)
            db.commit()
            return m.id
        finally:
            db.close()

    def batches_of(self, mid, number):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == mid, MedicineBatch.batch_number == number).all()
        finally:
            db.close()

    def test_concurrent_legacy_one_step_transfers_share_one_batch(self):
        """The legacy one-step transfer's find-or-create recovers the same way: one batch row, both quantities."""
        from app.models import Branch, StockMovement, User
        from app.modules.inventory import branch_service
        from app.schemas import StockTransferCreate

        mid = self.make_med("POUR-LEGACY")
        expiry = clock.today() + timedelta(days=300)
        type(self).n += 1  # shared shard database: the branch code must be unique across files
        db = SessionLocal()
        try:
            db.add(Branch(name_en="Legacy Dest", name_ar="فرع", code=f"LEG-{type(self).__name__}-{type(self).n}",
                          address="", phone="", manager_name="", is_main=False))
            db.flush()
            dst = db.query(Branch).filter(Branch.name_en == "Legacy Dest").one().id
            db.add(MedicineBatch(medicine_id=mid, branch_id=self.branch_id, batch_number="LOT-LEG",
                                 expiry_date=expiry, quantity=10, initial_quantity=10,
                                 purchase_price=100, selling_price=150, status="active"))
            db.commit()
        finally:
            db.close()

        loser = SessionLocal()
        admin = loser.query(User).filter(User.username == "admin").first()
        real_flush = loser.flush

        def winner_wins(*a, **k):
            if not any(isinstance(o, MedicineBatch) and o.branch_id == dst for o in loser.new):
                return real_flush(*a, **k)  # an earlier flush, before the destination batch insert
            # the batch insert flush: another worker's one-step transfer poured the same lot first. SQLite locks
            # the whole database once the loser deducted the source batch, so no second connection can play the
            # winner here (on Postgres only the new row's index probe would block); the row lands through the
            # loser's own connection, exactly what the recovery read sees after the winner commits
            from app.models.base import local_now
            loser.execute(MedicineBatch.__table__.insert().values(
                medicine_id=mid, branch_id=dst, batch_number="LOT-LEG", expiry_date=expiry, quantity=5,
                loose_units=0, initial_quantity=5, purchase_price=100, selling_price=150, status="active",
                created_at=local_now()))
            raise _unique_violation("uq_batch_active_number")

        try:
            with mock.patch.object(loser, "flush", side_effect=winner_wins):
                out = branch_service.create_stock_transfer(
                    loser, admin,
                    StockTransferCreate(from_branch_id=self.branch_id, to_branch_id=dst, medicine_id=mid, quantity=3))
            self.assertEqual(out["status"], "completed")  # the loser did not 500
        finally:
            loser.close()
        rows = [b for b in self.batches_of(mid, "LOT-LEG") if b.branch_id == dst]
        self.assertEqual(len(rows), 1)  # the loser poured into the winner's row
        self.assertEqual(rows[0].quantity, 8)  # 5 from the winner + 3 from the loser
        db = SessionLocal()
        try:
            moves = db.query(StockMovement).filter(
                StockMovement.medicine_id == mid, StockMovement.movement_type == "transfer_in",
                StockMovement.branch_id == dst).all()
            self.assertEqual(len(moves), 1)
            self.assertEqual(moves[0].batch_id, rows[0].id)  # the movement names the winning row
            src = db.query(MedicineBatch).filter(
                MedicineBatch.medicine_id == mid, MedicineBatch.branch_id == self.branch_id).one()
            self.assertEqual(src.quantity, 7)  # 10 - 3 shipped
        finally:
            db.close()

    def test_concurrent_first_pours_share_one_batch(self):
        """Two receives of the same lot with no destination batch yet: one batch row, both quantities in it."""
        mid = self.make_med("POUR-RACE")
        expiry = clock.today() + timedelta(days=300)
        loser = SessionLocal()

        def winner_wins(*a, **k):
            w = SessionLocal()
            transit_service._pour(w, self.branch_id, mid, _line("LOT-1", expiry), 5)
            w.commit()
            w.close()
            raise _unique_violation("uq_batch_active_number")

        try:
            with mock.patch.object(loser, "flush", side_effect=winner_wins):
                dest = transit_service._pour(loser, self.branch_id, mid, _line("LOT-1", expiry), 3)
            dest_id = dest.id
            loser.commit()  # must not re-raise: the loser's queued insert was expunged
        finally:
            loser.close()
        rows = self.batches_of(mid, "LOT-1")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].quantity, 8)  # 5 from the winner + 3 from the loser
        self.assertEqual(dest_id, rows[0].id)

    def test_concurrent_return_siblings_share_one_batch(self):
        """Two returns into the same closed lot: the loser restores into the winner's sibling row."""
        mid = self.make_med("POUR-RETURN")
        expiry = clock.today() + timedelta(days=300)
        db = SessionLocal()
        rb = MedicineBatch(medicine_id=mid, branch_id=self.branch_id, batch_number="LOT-X",
                           expiry_date=expiry, quantity=0, loose_units=0, initial_quantity=4,
                           purchase_price=100, selling_price=150, status="returned")
        db.add(rb)
        db.commit()
        rb_id = rb.id
        db.close()

        loser = SessionLocal()
        rb_loser = loser.query(MedicineBatch).get(rb_id)

        def winner_wins(*a, **k):
            w = SessionLocal()
            rb_w = w.query(MedicineBatch).get(rb_id)
            returns_service._receiving_batch_for_closed_lot(w, rb_w, 5)
            w.commit()
            w.close()
            raise _unique_violation("uq_batch_active_number")

        try:
            with mock.patch.object(loser, "flush", side_effect=winner_wins):
                target = returns_service._receiving_batch_for_closed_lot(loser, rb_loser, 3)
            target_id = target.id
            loser.commit()
        finally:
            loser.close()
        rows = self.batches_of(mid, "LOT-X")
        self.assertEqual(len(rows), 2)  # the closed original plus exactly one sibling
        sibling = [b for b in rows if b.id != rb_id][0]
        self.assertEqual(target_id, sibling.id)
        self.assertEqual(sibling.status, "active")

    def test_concurrent_po_receives_of_one_lot_get_the_duplicate_answer(self):
        """Two POs receiving the same lot at one branch at once: the loser gets batch_duplicate, not a 500."""
        from app.models import PurchaseOrder, PurchaseOrderItem, Supplier, User
        from app.modules.purchasing import purchases_service
        from app.schemas import ReceivePORequest

        mid = self.make_med("PO-RACE")
        expiry = clock.today() + timedelta(days=300)
        db = SessionLocal()
        sup = Supplier(name_en="Sup", name_ar="مورد")
        db.add(sup)
        db.flush()
        po_ids = []
        for n in ("PO-RA", "PO-RB"):
            po = PurchaseOrder(po_number=n, supplier_id=sup.id, branch_id=self.branch_id, status="pending",
                               approval_status="approved")
            db.add(po)
            db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=mid, quantity_ordered=10,
                                     quantity_received=0, unit_cost=100))
            db.flush()
            po_ids.append(po.id)
        db.commit()
        db.close()

        def payload_for(po_id):
            d = SessionLocal()
            item = d.query(PurchaseOrderItem).filter(PurchaseOrderItem.purchase_order_id == po_id).one()
            item_id = item.id
            d.close()
            return ReceivePORequest(items=[{"item_id": item_id, "quantity_received": 4,
                                            "batch_number": "LOT-1", "expiry_date": expiry}])

        loser = SessionLocal()
        loser_user = loser.query(User).filter(User.username == "admin").first()
        real_flush = loser.flush

        def winner_wins(*a, **k):
            if not any(isinstance(o, MedicineBatch) for o in loser.new):
                return real_flush(*a, **k)  # an earlier flush, before the batch insert
            # the batch insert flush: a concurrent receive of the same lot on another PO commits first
            w = SessionLocal()
            w_user = w.query(User).filter(User.username == "admin").first()
            purchases_service.receive_purchase_order(po_ids[1], payload_for(po_ids[1]), w, w_user)
            w.close()
            raise _unique_violation("uq_batch_active_number")

        from app.core.errors import ApiError
        try:
            with mock.patch.object(loser, "flush", side_effect=winner_wins):
                with self.assertRaises(ApiError) as ctx:
                    purchases_service.receive_purchase_order(po_ids[0], payload_for(po_ids[0]), loser, loser_user)
            self.assertEqual(ctx.exception.status_code, 400)
            self.assertEqual(ctx.exception.code, "batch_duplicate")
            loser.rollback()
        finally:
            loser.close()
        db = SessionLocal()
        rows = db.query(MedicineBatch).filter(
            MedicineBatch.medicine_id == mid, MedicineBatch.batch_number == "LOT-1").all()
        self.assertEqual(len(rows), 1)  # only the winner's batch exists
        self.assertEqual(rows[0].quantity, 4)
        db.close()
