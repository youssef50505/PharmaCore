"""Moving a batch's stock: one conditional UPDATE against the row's own value.

Split out of `app.shared.stock`. These four helpers only move a `MedicineBatch` row and never read a medicine's
pack, so they carry no dependency on the module that allocates stock. `app.shared.stock` re-exports all four.
"""

from typing import Optional

from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session

from app.core import clock
from app.models import MedicineBatch


def _loose_total(batch: MedicineBatch, tpb: int) -> int:
    return (batch.quantity or 0) * tpb + (batch.loose_units or 0)


def _adjust_loose(db: Optional[Session], batch: MedicineBatch, delta_tablets: int, tpb: int, *, at_least: Optional[int] = None) -> None:
    """Move a batch's stock by `delta_tablets` against the row's own current value, never against an earlier read.

    One invoice can touch the same batch twice: the same medicine sold as a box and as strips lands on the
    same row, and the box line deducts with its own conditional UPDATE. An ORM write of an absolute quantity
    computed before that UPDATE puts the box back at flush time, so the shelf keeps stock it sold. With a
    session the row is read again, the arithmetic stays in whole tablets, and the UPDATE only lands on the
    quantities it read (compare-and-swap); `at_least` refuses a deduction that the row can no longer cover,
    so the losing terminal is turned away instead of driving stock negative."""
    state = inspect(batch)
    if db is None or state.pending or batch.id is None:  # no row yet (a lot created in this transaction)
        total = _loose_total(batch, tpb) + delta_tablets
        if total < 0:
            raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
        batch.quantity = total // tpb
        batch.loose_units = total % tpb
        return
    row = db.execute(
        select(MedicineBatch.quantity, MedicineBatch.loose_units).where(MedicineBatch.id == batch.id)
    ).first()
    if row is None:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    boxes, loose = row[0] or 0, row[1] or 0
    total = boxes * tpb + loose + delta_tablets
    if total < 0 or (at_least is not None and boxes * tpb + loose < at_least):
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    res = db.execute(
        update(MedicineBatch)
        .where(
            MedicineBatch.id == batch.id,
            MedicineBatch.quantity == boxes,
            func.coalesce(MedicineBatch.loose_units, 0) == loose,
        )
        .values(quantity=total // tpb, loose_units=total % tpb)
    )
    if res.rowcount != 1:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    db.expire(batch, ["quantity", "loose_units"])


def deduct_tablets(batch: MedicineBatch, tablets: int, tpb: int, db: Optional[Session] = None) -> None:
    """Take `tablets` off the batch. Atomic when a session is given, so it composes with a box deduction."""
    _adjust_loose(db, batch, -tablets, tpb, at_least=tablets)


def atomic_deduct_batch(db: Session, batch_id: int, qty: int) -> None:
    """Atomic conditional stock deduction preventing negative quantities even under contention."""
    today = clock.today()
    res = db.execute(
        update(MedicineBatch)
        .where(
            MedicineBatch.id == batch_id,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
            MedicineBatch.quantity >= qty,
        )
        .values(quantity=MedicineBatch.quantity - qty)
    )
    if res.rowcount != 1:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
