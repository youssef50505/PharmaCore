"""Stock arithmetic: pack sizes, unit costs, FEFO allocation and atomic batch adjustments."""

from typing import List, Optional, Tuple

from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import IS_SQLITE
from app.models import MedicineBatch
from app.shared.values import D


def tablets_per_box(med) -> int:
    return max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)


def ledger_row(med, boxes: int) -> dict:
    """quantity_change and units_per_box for a stock movement that counted whole boxes: the ledger counts tablets."""
    upb = tablets_per_box(med) if med is not None else 1
    return {"quantity_change": boxes * upb, "units_per_box": upb}


def ledger_tablets(med, tablets: int) -> dict:
    """quantity_change and units_per_box for a stock movement already counted in tablets (a loose-tablet transfer)."""
    upb = tablets_per_box(med) if med is not None else 1
    return {"quantity_change": tablets, "units_per_box": upb}


def unit_size(med, unit: str) -> int:
    """How many tablets one selling unit holds. Raises ValueError for a unit this medicine cannot be sold in."""
    return _size_in_tablets(unit, tablets_per_box(med), max(1, med.tablets_per_strip or 1))


def _size_in_tablets(unit: str, tpb: int, tps: int) -> int:
    """The unit_size rule stated on the two pack numbers, so a sale line's own pack can be used instead of the
    medicine's current one."""
    if unit == "box":
        return tpb
    if unit == "strip":
        if tpb <= tps:  # a box of one strip is not sold by strip
            raise ValueError("This medicine is not sold by strip.")
        return tps
    if unit == "tablet":
        if tpb <= 1:
            raise ValueError("This medicine is not sold by tablet.")
        return 1
    raise ValueError("Unknown unit.")


def unit_cost_share(line_cost, line_unit: str, med, unit: str, line=None):
    """What one returned unit costs against a line that was sold in `line_unit`.

    A line sold by the box carries the box cost, so strips or tablets handed back off it are a fraction of that
    box, never a whole box. A line sold by the tablet already carries the per-tablet cost. The fraction is taken
    on the pack the line was sold under when the caller passes the sale line: a pack correction made after the
    sale must not move the cost the shop takes off. A line from before migration 0066 records no pack, so it
    falls back to the medicine's pack, the only answer an old row leaves. An unknown unit keeps the line's own
    cost, which is what the code did before."""
    base = line_unit or "box"
    want = unit or base
    tpb = int(getattr(line, "tablets_per_box", 0) or 0)
    tps = int(getattr(line, "tablets_per_strip", 0) or 0)
    if (tpb <= 0 or tps <= 0) and med is not None:
        tpb, tps = tablets_per_box(med), max(1, med.tablets_per_strip or 1)
    if tpb <= 0 or tps <= 0:
        return D(line_cost)
    try:
        line_size = _size_in_tablets(base, tpb, tps)
        unit_s = _size_in_tablets(want, tpb, tps)
    except ValueError:
        return D(line_cost)
    if not line_size or line_size == unit_s:
        return D(line_cost)
    return D(line_cost) * D(unit_s) / D(line_size)


def allocate_fefo_tablets(
    db: Session, med, branch_id: int, tablets_needed: int
) -> List[Tuple[MedicineBatch, int]]:
    """FEFO allocation in tablets. Opened boxes (loose tablets) are used first inside each batch."""
    today = clock.today()
    tpb = tablets_per_box(med)
    q = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.medicine_id == med.id,
            MedicineBatch.branch_id == branch_id,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
        )
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if not IS_SQLITE:
        # populate_existing: the sale already loaded these batch rows (stock check) before the lock; without it the
        # ORM keeps the stale quantity and deduct_tablets writes it back, losing other terminals' sales.
        q = q.with_for_update().populate_existing()
    batches = [b for b in q.all() if b.quantity > 0 or (b.loose_units or 0) > 0]
    total = sum(b.quantity * tpb + (b.loose_units or 0) for b in batches)
    if total < tablets_needed:
        raise ValueError(
            f"Insufficient non-expired stock (requested {tablets_needed} tablets, available {total}). Expired batches are blocked."
        )
    out: List[Tuple[MedicineBatch, int]] = []
    remaining = tablets_needed
    for b in batches:
        if remaining <= 0:
            break
        take = min(b.quantity * tpb + (b.loose_units or 0), remaining)
        out.append((b, take))
        remaining -= take
    return out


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


def restore_tablets(batch: MedicineBatch, tablets: int, tpb: int, db: Optional[Session] = None) -> None:
    """Put `tablets` back into the batch, atomically when a session is given."""
    _adjust_loose(db, batch, tablets, tpb)


def allocate_fefo_batches(
    db: Session, medicine_id: int, branch_id: int, qty_needed: int
) -> List[Tuple[MedicineBatch, int]]:
    """Allocate stock strictly from non-expired active batches ordered by earliest expiry (FEFO)."""
    today = clock.today()
    q = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.medicine_id == medicine_id,
            MedicineBatch.branch_id == branch_id,
            MedicineBatch.status == "active",
            MedicineBatch.quantity > 0,
            MedicineBatch.expiry_date > today,
        )
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if not IS_SQLITE:
        q = q.with_for_update().populate_existing()  # fresh quantities after the lock (see allocate_fefo_tablets)
    batches = q.all()

    total_available = sum(b.quantity for b in batches)
    if total_available < qty_needed:
        raise ValueError(
            f"Insufficient non-expired stock (requested {qty_needed}, available {total_available}). Expired batches are blocked."
        )

    allocations: List[Tuple[MedicineBatch, int]] = []
    remaining = qty_needed
    for batch in batches:
        if remaining <= 0:
            break
        take = min(batch.quantity, remaining)
        allocations.append((batch, take))
        remaining -= take
    return allocations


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
