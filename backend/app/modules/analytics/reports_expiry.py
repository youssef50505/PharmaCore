"""Expiry reports: what is at risk per branch, and the batch-by-batch action list a pharmacist works from.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.permissions import effective_roles
from app.core.security import in_own_branch
from app.models import Branch, Medicine, MedicineBatch, SystemSetting, User
from app.shared.pack_cost import tablets_per_box
from app.shared.services import D, money_float


def expiry_by_branch(db: Session, current_user: User):
    if not effective_roles(current_user) & {"admin", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    today = clock.today()
    near_days = _near_expiry_days(db)
    zero = lambda: {"expired_value": Decimal("0"), "near_value": Decimal("0"), "expired_batches": 0, "near_batches": 0}  # noqa: E731
    per: dict[int, dict] = {}
    # loose tablets of an opened box are stock at risk too (same rule as _expiry_cost): pro-rata share of a box
    batches = (
        db.query(MedicineBatch.branch_id, MedicineBatch.quantity, MedicineBatch.loose_units,
                 MedicineBatch.purchase_price, MedicineBatch.expiry_date,
                 Medicine.strips_per_box, Medicine.tablets_per_strip)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
                MedicineBatch.expiry_date <= today + timedelta(days=near_days))
        .all()
    )
    for b in batches:
        t = per.setdefault(b.branch_id, zero())
        tpb = tablets_per_box(b)
        v = (D(b.quantity) + _loose_box_share(b.loose_units, tpb)) * D(b.purchase_price)
        if b.expiry_date <= today:
            t["expired_value"] += v
            t["expired_batches"] += 1
        else:
            t["near_value"] += v
            t["near_batches"] += 1
    rows = []
    for br in db.query(Branch).filter(~Branch.code.like("~deleted~%")).order_by(Branch.id).all():
        if not in_own_branch(current_user, br.id):
            continue  # an inventory manager sees his own branch only; the owner sees all
        t = per.get(br.id, zero())
        rows.append({
            "branch_id": br.id, "name_en": br.name_en, "name_ar": br.name_ar,
            "expired_value": money_float(t["expired_value"]), "near_value": money_float(t["near_value"]),
            "total_at_risk": money_float(t["expired_value"] + t["near_value"]),
            "expired_batches": t["expired_batches"], "near_batches": t["near_batches"],
        })
    rows.sort(key=lambda r: r["total_at_risk"], reverse=True)
    return {
        "near_expiry_days": near_days,
        "branches": rows,
        "totals": {
            "expired_value": money_float(sum((D(r["expired_value"]) for r in rows), Decimal("0"))),
            "near_value": money_float(sum((D(r["near_value"]) for r in rows), Decimal("0"))),
            "total_at_risk": money_float(sum((D(r["total_at_risk"]) for r in rows), Decimal("0"))),
        },
    }

def _near_expiry_days(db: Session) -> int:
    """The owner's near_expiry_days setting (default 60): the window the alerts and both expiry reports use."""
    row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
    try:
        return max(1, int(float(row.value))) if row and row.value not in (None, "") else 60
    except (TypeError, ValueError):
        return 60

def _loose_box_share(loose_units: int, tablets_per_box: int) -> Decimal:
    """An opened box's leftover tablets as their share of a box: 7 loose of a 20-tablet box are 0.35. Both expiry
    reports price loose stock by this fraction (one at cost, one at shelf price), so it lives here once."""
    return D(loose_units or 0) / D(tablets_per_box)

def _expiry_action_row(batch: MedicineBatch, medicine: Medicine, branch: Branch, today: date) -> dict:
    """One batch as the pharmacist sees it: sellable units, what it would still bring in, and its bucket.
    Cost and margin never appear here (they stay in expiry_by_branch, which keeps its own permissions)."""
    tpb = tablets_per_box(medicine)
    loose = int(batch.loose_units or 0)
    boxes = int(batch.quantity or 0)
    # what the batch would still bring in: boxes at the shelf price, loose tablets as their share of a box
    sell_price = D(medicine.selling_price or 0)
    sale_value = D(boxes) * sell_price + _loose_box_share(loose, tpb) * sell_price
    days_left = (batch.expiry_date - today).days
    bucket = "expired" if days_left <= 0 else ("within_30" if days_left <= 30 else "within_window")
    return {
        "batch_id": batch.id,
        "medicine_id": medicine.id,
        "name_en": medicine.name_en,
        "name_ar": medicine.name_ar,
        "branch_id": branch.id,
        "branch_name_en": branch.name_en,
        "branch_name_ar": branch.name_ar,
        "batch_number": batch.batch_number,
        "expiry_date": batch.expiry_date.isoformat(),
        "days_left": days_left,
        "quantity": boxes,
        "loose_units": loose,
        "tablets_per_box": tpb,
        "sale_value": money_float(sale_value),
        "supplier_name_en": batch.supplier.name_en if getattr(batch, "supplier", None) else None,
        "supplier_name_ar": batch.supplier.name_ar if getattr(batch, "supplier", None) else None,
        "purchase_order_id": batch.purchase_order_id,
        "returnable": batch.purchase_order_id is not None,
        "bucket": bucket,
    }

def _expiry_action_totals(rows: list[dict]) -> dict:
    """Batch count and at-risk value, overall and per bucket."""
    return {
        "batches": len(rows),
        "sale_value": money_float(sum((D(r["sale_value"]) for r in rows), Decimal("0"))),
        "by_bucket": [
            {
                "bucket": key,
                "batches": sum(1 for r in rows if r["bucket"] == key),
                "sale_value": money_float(sum((D(r["sale_value"]) for r in rows if r["bucket"] == key), Decimal("0"))),
            }
            for key in ("expired", "within_30", "within_window")
        ],
    }

def expiry_action_report(db: Session, current_user: User, branch_id: Optional[int] = None):
    """Every batch a pharmacist has to do something about, in a branch he is allowed to see.

    The per-branch expiry totals answer "how much is at risk"; this answers "which batch, on which shelf, and
    what do I do with it": the quantity in sellable units (boxes plus the loose tablets of an opened box), what
    it would still sell for, the supplier and whether the batch came in on a purchase order (so a return is
    possible), and a bucket. Cost and margin never appear here - that stays with the owner and the stock
    manager in expiry_by_branch, which keeps its own permissions.
    """
    from app.modules.analytics.reports_service import check_branch  # the guard stays in the service
    if not effective_roles(current_user) & {"admin", "pharmacist", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    check_branch(db, branch_id)
    today = clock.today()
    near_days = _near_expiry_days(db)
    q = (
        db.query(MedicineBatch, Medicine, Branch)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .join(Branch, Branch.id == MedicineBatch.branch_id)
        .filter(or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
                MedicineBatch.expiry_date <= today + timedelta(days=near_days))
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    rows = []
    for batch, medicine, branch in q.order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc()).all():
        if not in_own_branch(current_user, branch.id):
            continue  # a pharmacist sees his own branch only; the owner sees every branch
        rows.append(_expiry_action_row(batch, medicine, branch, today))
    return {"today": today.isoformat(), "near_expiry_days": near_days, "rows": rows, "totals": _expiry_action_totals(rows)}
