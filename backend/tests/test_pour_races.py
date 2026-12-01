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
