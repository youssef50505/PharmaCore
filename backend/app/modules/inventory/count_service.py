"""Scan-based stock counts. A count is a draft for one branch: people (or phones) scan medicine barcodes and the counted
units add up per batch. Nothing in stock changes until the count is applied, and then it goes through the normal
stocktake (movements, audit, session report).

Drift rule: sales and transfers keep happening while shelves are counted. Each line remembers the system quantity at its
latest scan; applying sets the batch to counted + (system now - system at scan), so movements after the scan are kept and
the variance equals counted minus the system quantity at scan. Batches nobody scanned are not touched."""
from typing import Optional

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.permissions import can_see_cost
from app.core.security import in_own_branch, log_audit
from app.modules.catalog.medicines_service import _barcode_forms
from app.modules.inventory import stocktake_approval
from app.models import Branch, MedicineBatch, Medicine, StockCount, StockCountLine, User
from app.models.base import local_now
from app.schemas import StockAdjustmentIn, StocktakeItemIn
from app.shared.services import tablets_per_box
from app.shared.search import normalize_digits

_NOT_COUNTABLE = ("disposed", "returned")


def _resolve_branch(db: Session, user: User, branch_id: Optional[int]) -> int:
    branch_id = branch_id or user.branch_id
    if not branch_id:
        raise ApiError(400, "branch_required", "Choose the branch to count.")
    if not in_own_branch(user, branch_id):
        raise ApiError(403, "branch_forbidden", "You can only count stock in your own branch.")
    if db.query(Branch.id).filter(Branch.id == branch_id).first() is None:  # the owner can name any branch, but it has to exist
        raise ApiError(404, "branch_not_found", "Branch not found.")
    return branch_id


def _load(db: Session, user: User, count_id: int) -> StockCount:
    c = db.query(StockCount).options(joinedload(StockCount.lines).joinedload(StockCountLine.batch).joinedload(MedicineBatch.medicine)).filter(StockCount.id == count_id).first()
    if not c:
        raise ApiError(404, "count_not_found", "Stock count not found.")
    if not in_own_branch(user, c.branch_id):
        raise ApiError(403, "branch_forbidden", "You can only count stock in your own branch.")
    return c


def _head(c: StockCount) -> dict:
    return {"id": c.id, "branch_id": c.branch_id, "status": c.status, "note": c.note or "", "lines": len(c.lines),
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "applied_at": c.applied_at.isoformat() if c.applied_at else None, "stocktake_session_id": c.stocktake_session_id,
            "approval_reason": c.approval_reason or "", "variance_gross_value": c.variance_gross_value,
            "review_note": c.review_note or "", "reviewed_at": c.reviewed_at.isoformat() if c.reviewed_at else None}


def create_count(db: Session, user: User, branch_id: Optional[int], note: str) -> dict:
    c = StockCount(branch_id=_resolve_branch(db, user, branch_id), created_by=user.id, note=(note or "").strip())
    db.add(c)
    db.flush()
    log_audit(db, "STOCK_COUNT_OPENED", "inventory", str(c.id), f"Stock count #{c.id} opened.", user=user)
    db.commit()
    return _head(c)


def list_counts(db: Session, user: User, status: str, limit: int, offset: int) -> dict:
    q = db.query(StockCount).options(joinedload(StockCount.lines))
    if status:
        q = q.filter(StockCount.status == status)
    if user.branch_id and not in_own_branch(user, None):
        q = q.filter(StockCount.branch_id == user.branch_id)
    rows = q.order_by(StockCount.id.desc()).offset(offset).limit(limit).all()
    return {"rows": [_head(c) for c in rows], "total": q.count()}


def _line_row(l: StockCountLine, cost_visible: bool) -> dict:
    b = l.batch
    variance = l.counted_quantity - l.system_snapshot
    loose_counted = l.loose_quantity or 0
    loose_at_scan = l.system_snapshot_loose or 0
    row = {
        "batch_id": l.batch_id, "medicine_id": b.medicine_id,
        "medicine_name_en": b.medicine.name_en, "medicine_name_ar": b.medicine.name_ar, "barcode": b.medicine.barcode,
        "batch_number": b.batch_number, "expiry_date": b.expiry_date.isoformat(),
        # the boxes and the opened box's tablets, each with the unit it is counted in
        "counted_quantity": l.counted_quantity, "counted_loose_quantity": loose_counted,
        "system_quantity": b.quantity, "system_loose_units": b.loose_units or 0,
        "system_at_scan": l.system_snapshot, "system_at_scan_loose": loose_at_scan,
        "variance": variance, "variance_loose": loose_counted - loose_at_scan,
    }
    if cost_visible:
        # a tablet of an opened box is worth its share of the box at the same price
        pack = tablets_per_box(b.medicine) if b.medicine is not None else 1
        row["variance_value"] = round((variance + row["variance_loose"] / pack) * float(b.purchase_price or 0), 2)
    return row


def count_detail(db: Session, user: User, count_id: int) -> dict:
    c = _load(db, user, count_id)
    cost = can_see_cost(user)
    rows = sorted((_line_row(l, cost) for l in c.lines), key=lambda r: (r["variance"] == 0, r["medicine_name_en"], r["batch_number"]))
    scanned = {l.batch_id for l in c.lines}
    # an opened box holds no whole boxes but still holds tablets: a loose-only batch is stock left to count
    uncounted = db.query(MedicineBatch.id).filter(
        MedicineBatch.branch_id == c.branch_id,
        (MedicineBatch.quantity > 0) | (MedicineBatch.loose_units > 0),
        MedicineBatch.status.notin_(_NOT_COUNTABLE),
    ).all()
    out = _head(c)
    out.update({
        "rows": rows,
        "units_counted": sum(r["counted_quantity"] for r in rows), "unit": "box",
        "units_counted_loose": sum(r["counted_loose_quantity"] for r in rows), "loose_unit": "tablet",
        "lines_with_variance": sum(1 for r in rows if r["variance"] or r["variance_loose"]),
        "variance_units": sum(r["variance"] for r in rows),
        "variance_loose_units": sum(r["variance_loose"] for r in rows),
        "uncounted_batches": sum(1 for (i,) in uncounted if i not in scanned),
    })
    if cost:
        out["variance_value"] = round(sum(r["variance_value"] for r in rows), 2)
    return out


def _require_open(c: StockCount) -> None:
    if c.status != "open":
        raise ApiError(400, "count_not_open", f"Stock count #{c.id} is {c.status}.")


def scan(db: Session, user: User, count_id: int, barcode: str, batch_number: str, quantity: int, mode: str,
         loose_quantity: int = 0) -> dict:
    barcode = normalize_digits(barcode).strip()  # a scanner, an Arabic keypad and a carton GTIN-14 all name the same medicine
    with WRITE_LOCK:
        c = _load(db, user, count_id)
        _require_open(c)
        med = db.query(Medicine).filter(Medicine.barcode.in_(_barcode_forms(barcode))).order_by(Medicine.barcode != barcode, Medicine.id).first()
        if not med:
            raise ApiError(404, "medicine_not_found", "No medicine has this barcode.")
        batches = db.query(MedicineBatch).filter(
            MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == c.branch_id, MedicineBatch.status.notin_(_NOT_COUNTABLE),
        ).order_by(MedicineBatch.expiry_date, MedicineBatch.id).all()
        wanted = (batch_number or "").strip().lower()
        if wanted:
            batches = [b for b in batches if (b.batch_number or "").lower() == wanted]
        if not batches:
            raise ApiError(404, "batch_not_found", "This branch has no batch of this medicine to count.")
        if len(batches) > 1:  # the barcode does not say which lot: let the counter pick, never guess
            return {"status": "batch_required", "medicine_id": med.id, "medicine_name_en": med.name_en, "medicine_name_ar": med.name_ar,
                    "candidates": [{"batch_id": b.id, "batch_number": b.batch_number, "expiry_date": b.expiry_date.isoformat(), "system_quantity": b.quantity} for b in batches]}
        batch = batches[0]
        line = db.query(StockCountLine).filter(StockCountLine.count_id == c.id, StockCountLine.batch_id == batch.id).first()
        created = False
        if line is None:
            line = StockCountLine(count_id=c.id, batch_id=batch.id, counted_quantity=quantity, loose_quantity=loose_quantity,
                                  system_snapshot=batch.quantity, system_snapshot_loose=batch.loose_units or 0)
            db.add(line)
            try:
                db.flush()
                created = True
            except IntegrityError:  # another device scanned this batch for the first time at the same moment
                db.rollback()
                line = db.query(StockCountLine).filter(StockCountLine.count_id == c.id, StockCountLine.batch_id == batch.id).first()
        if not created:
            expr = StockCountLine.counted_quantity + quantity if mode == "add" else quantity  # in SQL so parallel scans add up
            loose_expr = StockCountLine.loose_quantity + loose_quantity if mode == "add" else loose_quantity
            db.execute(update(StockCountLine).where(StockCountLine.id == line.id).values(
                counted_quantity=expr, loose_quantity=loose_expr,
                system_snapshot=batch.quantity, system_snapshot_loose=batch.loose_units or 0))
        db.commit()
        line = db.query(StockCountLine).filter(StockCountLine.count_id == c.id, StockCountLine.batch_id == batch.id).first()
        return {"status": "counted", **_line_row(line, can_see_cost(user)), "batch_id": batch.id}


def remove_line(db: Session, user: User, count_id: int, batch_id: int) -> dict:
    with WRITE_LOCK:
        c = _load(db, user, count_id)
        _require_open(c)
        line = next((l for l in c.lines if l.batch_id == batch_id), None)
        if not line:
            raise ApiError(404, "batch_not_found", "This batch is not in the count.")
        db.delete(line)
        db.commit()
    return {"status": "removed", "batch_id": batch_id}


def cancel(db: Session, user: User, count_id: int) -> dict:
    with WRITE_LOCK:
        c = _load(db, user, count_id)
        if c.status not in ("open", "awaiting_approval"):
            raise ApiError(400, "count_not_open", f"Stock count #{c.id} is {c.status}.")
        c.status = "cancelled"
        log_audit(db, "STOCK_COUNT_CANCELLED", "inventory", str(c.id), f"Stock count #{c.id} cancelled.", user=user)
        db.commit()
        return _head(c)


def _items(c: StockCount) -> list:
    # send the raw count with its snapshot: apply_stocktake re-reads each batch FOR UPDATE and keeps any
    # sale committed between the read here and the write there; adjusting here would bake a pre-lock read
    return [StocktakeItemIn(batch_id=l.batch_id, physical_quantity=l.counted_quantity, expected_quantity=l.system_snapshot,
                            physical_loose=l.loose_quantity or 0, expected_loose=l.system_snapshot_loose or 0,
                            reason=f"Stock count #{c.id}") for l in c.lines]


def _assess(db: Session, user: User, c: StockCount) -> dict:
    return stocktake_approval.requires_owner(
        db, user, [stocktake_approval.boxes_equivalent(l.batch, l.counted_quantity, l.loose_quantity or 0,
                                                       l.system_snapshot, l.system_snapshot_loose or 0) for l in c.lines])


def _run_apply(db: Session, user: User, count_id: int, from_status: str, items: list) -> dict:
    from app.modules.inventory import stock_service
    # claim the count first so two simultaneous applies cannot both adjust stock
    claimed = db.execute(update(StockCount).where(StockCount.id == count_id, StockCount.status == from_status).values(status="applied", applied_at=local_now()))
    db.commit()
    if claimed.rowcount != 1:
        raise ApiError(400, "count_not_open", f"Stock count #{count_id} is no longer waiting to be applied.")
    try:
        result = stock_service.apply_stocktake(items=items, db=db, current_user=user)
    except Exception:
        db.rollback()
        db.execute(update(StockCount).where(StockCount.id == count_id).values(status=from_status, applied_at=None))
        db.commit()
        raise
    db.execute(update(StockCount).where(StockCount.id == count_id).values(stocktake_session_id=result["session_id"]))
    db.commit()
    return {"id": count_id, "status": "applied", "stocktake_session_id": result["session_id"], "adjusted_count": result["adjusted_count"], "results": result["results"]}


def apply(db: Session, user: User, count_id: int) -> dict:
    """Apply the count, or, when its variance is over the owner's limits and the user is not an admin, send it for approval."""
    with WRITE_LOCK:
        c = _load(db, user, count_id)
        _require_open(c)
        if not c.lines:
            raise ApiError(400, "count_empty", "Scan at least one item before applying the count.")
        items = _items(c)
        a = _assess(db, user, c)
        if a["needs_approval"]:
            c.status = "awaiting_approval"
            c.variance_gross_value = a["gross_value"]
            c.approval_reason = a["reason"]
            c.reviewed_by, c.reviewed_at, c.review_note = None, None, ""
            log_audit(db, "STOCK_COUNT_SENT_FOR_APPROVAL", "inventory", str(c.id),
                      f"Stock count #{c.id} differs by {a['gross_value']:.2f} (limit by {a['reason']}); waiting for the owner.", user=user)
            db.commit()
            return {**_head(c), "needs_approval": True, "gross_value": a["gross_value"], "system_value": a["system_value"],
                    "value_limit": a["value_limit"], "pct_limit": a["pct_limit"]}
        return _run_apply(db, user, count_id, "open", items)


def hold_adjustment(db: Session, user: User, batch, delta: int, reason: str, approval: dict,
                    movement_type: str = "adjustment_out") -> dict:
    """Record an over-limit shelf correction as a one-line count waiting for the owner (#1803).

    The shelf does not move here. The adjustment is the count's single line, so approving it applies the same change
    the screen asked for through the same apply path, and the owner finds it where counts already wait. The line
    carries the system quantity at the moment it was held, which is the drift rule the counts already use.
    """
    c = StockCount(
        branch_id=batch.branch_id,
        created_by=user.id,
        note=(reason or "").strip() or "Stock adjustment over the owner's limit",
        status="awaiting_approval",
        variance_gross_value=approval["gross_value"],
        approval_reason=approval["reason"],
        adjustment_type=movement_type,
    )
    db.add(c)
    db.flush()
    db.add(
        StockCountLine(
            count_id=c.id,
            batch_id=batch.id,
            counted_quantity=max(0, batch.quantity + delta),
            loose_quantity=batch.loose_units or 0,
            system_snapshot=batch.quantity,
            system_snapshot_loose=batch.loose_units or 0,
        )
    )
    log_audit(db, "STOCK_ADJUSTMENT_SENT_FOR_APPROVAL", "inventory", str(c.id),
              f"Adjustment {delta:+d} on batch {batch.batch_number} is worth {approval['gross_value']:.2f} "
              f"(limit by {approval['reason']}); waiting for the owner.", user=user, severity="warning")
    db.commit()
    db.refresh(c)
    return {**_head(c), "needs_approval": True, "gross_value": approval["gross_value"],
            "value_limit": approval["value_limit"], "pct_limit": approval["pct_limit"]}


def approve(db: Session, user: User, count_id: int, note: str) -> dict:
    with WRITE_LOCK:
        c = _load(db, user, count_id)
        if c.status != "awaiting_approval":
            raise ApiError(400, "count_not_awaiting_approval", f"Stock count #{c.id} is not waiting for approval.")
        # the point of the hold is a second pair of eyes: whoever sent the count cannot be the one who clears it
        if c.created_by and c.created_by == user.id:
            raise ApiError(400, "count_self_approval",
                           "This count is waiting for the owner; the person who sent it cannot approve it.")
        c.reviewed_by, c.reviewed_at, c.review_note = user.id, local_now(), (note or "").strip()
        log_audit(db, "STOCK_COUNT_APPROVED", "inventory", str(c.id), f"Stock count #{c.id} approved.", user=user)
        db.commit()
        if c.adjustment_type:
            return _apply_held_adjustment(db, user, c)
        return _run_apply(db, user, count_id, "awaiting_approval", _items(c))


def _apply_held_adjustment(db: Session, user: User, c: StockCount) -> dict:
    """Apply a held shelf correction as the adjustment it was (#1803).

    Through `adjust_inventory`, not the count apply: the movement has to say what happened. A damage written off
    against the owner's limit stays a damage and a gain stays a gain; booked as a stocktake, both would disappear
    into the counted bucket and the loss reports would read them as a recount.
    """
    from app.modules.inventory import stock_service  # local: stock_service holds its adjustments here

    line = c.lines[0]
    delta = line.counted_quantity - line.system_snapshot
    if delta:
        stock_service.adjust_inventory(
            StockAdjustmentIn(
                medicine_id=line.batch.medicine_id,
                batch_id=line.batch_id,
                branch_id=c.branch_id,
                movement_type=c.adjustment_type,
                quantity=abs(delta),
                reason=(c.note or "").strip() or "Approved shelf adjustment",
            ),
            db,
            user,
        )
    c.status = "applied"
    c.applied_at = local_now()
    log_audit(db, "STOCK_ADJUSTMENT_APPROVED", "inventory", str(c.id),
              f"Adjustment {delta:+d} on batch {line.batch.batch_number} approved and applied.", user=user)
    db.commit()
    return _head(c)


def reject(db: Session, user: User, count_id: int, note: str) -> dict:
    """Back to open so the counter can recount or fix lines; nothing in stock changed."""
    with WRITE_LOCK:
        c = _load(db, user, count_id)
        if c.status != "awaiting_approval":
            raise ApiError(400, "count_not_awaiting_approval", f"Stock count #{c.id} is not waiting for approval.")
        c.status = "open"
        c.reviewed_by, c.reviewed_at, c.review_note = user.id, local_now(), (note or "").strip()
        log_audit(db, "STOCK_COUNT_REJECTED", "inventory", str(c.id), f"Stock count #{c.id} sent back for a recount.", user=user)
        db.commit()
        return _head(c)
