"""Stock arithmetic: pack sizes, unit costs, FEFO allocation and atomic batch adjustments."""

from typing import List, Optional, Tuple

from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import IS_SQLITE
from app.models import MedicineBatch
from app.shared.values import D
from app.shared.stock_adjust import (  # noqa: F401  (moved out; these names stay importable here)
    _loose_total,
    _adjust_loose,
    deduct_tablets,
    atomic_deduct_batch
)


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
