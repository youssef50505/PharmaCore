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
from app.shared.pack_cost import (  # noqa: F401  (moved out; these names stay importable here)
    tablets_per_box,
    ledger_tablets,
    unit_cost_share,
    _size_in_tablets
)


def ledger_row(med, boxes: int) -> dict:
    """quantity_change and units_per_box for a stock movement that counted whole boxes: the ledger counts tablets."""
    upb = tablets_per_box(med) if med is not None else 1
    return {"quantity_change": boxes * upb, "units_per_box": upb}


def unit_size(med, unit: str) -> int:
    """How many tablets one selling unit holds. Raises ValueError for a unit this medicine cannot be sold in."""
    return _size_in_tablets(unit, tablets_per_box(med), max(1, med.tablets_per_strip or 1))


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
