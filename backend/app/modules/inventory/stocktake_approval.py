"""When does a stock count need the owner's approval?

Design (owner delegated the choice, 2026-11-30): two limits, either one triggers approval, both owner-settable.
* stocktake_approval_value: gross variance value in EGP at cost (default 500).
* stocktake_approval_pct: gross variance value as a percent of the system value of the counted lines (default 10).
Gross means every line counts as |units off| x cost, so a surplus on one item does not hide a shortage on another.
The percent limit only applies once the gross value is at least a fifth of the value limit (100 EGP by default), so a
two-box count that is one box off does not need the owner. 0 turns a limit off; both 0 means no approval step.
An admin (the owner) is never held back: only other roles wait for approval."""
from typing import Iterable, Tuple

from sqlalchemy.orm import Session

from decimal import Decimal
from app.core.errors import ApiError
from app.core.permissions import has_role
from app.models import User
from app.shared.services import D, get_settings_dict, money_float, tablets_per_box

DEFAULT_VALUE_LIMIT = Decimal("500")
DEFAULT_PCT_LIMIT = Decimal("10")


def _setting(settings: dict, key: str, default: Decimal) -> Decimal:
    raw = settings.get(key)
    if raw in (None, ""):
        return default
    try:
        return max(Decimal("0"), Decimal(str(raw)))
    except Exception:
        return default


def boxes_equivalent(batch, counted_qty: int, counted_loose: int, expected_qty, expected_loose):
    """The (system, counted, cost) triple the limits read, for a batch counted in boxes plus loose tablets.

    An opened box holds no whole boxes but still holds tablets, so the loose ones count as their share of a box under
    the same drift rule as the boxes; otherwise a shortfall of tablets is invisible to the approval limits.
    """
    pack = max(1, tablets_per_box(batch.medicine) if batch.medicine is not None else 1)
    now_boxes, now_loose = batch.quantity, batch.loose_units or 0
    new_boxes = counted_qty if expected_qty is None else max(0, counted_qty + now_boxes - expected_qty)
    new_loose = counted_loose if expected_loose is None else max(0, counted_loose + now_loose - expected_loose)
    system = D(now_boxes) + D(now_loose) / D(pack)
    counted = D(new_boxes) + D(new_loose) / D(pack)
    return (system, counted, batch.purchase_price)


def assess(db: Session, lines: Iterable[Tuple[int, int, object]]) -> dict:
    """lines: (system quantity, new quantity, unit cost). Returns gross value, system value and which limit (if any) is exceeded."""
    gross, system = Decimal("0"), Decimal("0")
    for system_qty, new_qty, cost in lines:
        gross += abs(D(new_qty) - D(system_qty)) * D(cost)
        system += D(system_qty) * D(cost)
    settings = get_settings_dict(db)
    value_limit = _setting(settings, "stocktake_approval_value", DEFAULT_VALUE_LIMIT)
    pct_limit = _setting(settings, "stocktake_approval_pct", DEFAULT_PCT_LIMIT)
    reason = ""
    if value_limit > 0 and gross > value_limit:
        reason = "value"
    elif pct_limit > 0 and gross >= value_limit / 5 and system > 0 and gross * 100 > system * pct_limit:
        reason = "percent"
    elif pct_limit > 0 and system == 0 and gross > 0 and gross >= value_limit / 5:
        reason = "percent"  # counted stock that the system thought was empty
    return {"gross_value": money_float(gross), "system_value": money_float(system), "reason": reason,
            "value_limit": float(value_limit), "pct_limit": float(pct_limit)}


def requires_owner(db: Session, user: User, lines) -> dict:
    """assess() plus whether this user has to wait: only non-admins do."""
    a = assess(db, lines)
    a["needs_approval"] = bool(a["reason"]) and not has_role(user, "admin")
    return a


def refuse_if_needed(db: Session, user: User, lines) -> None:
    a = requires_owner(db, user, lines)
    if a["needs_approval"]:
        raise ApiError(400, "stocktake_needs_approval",
                       f"This count differs by {a['gross_value']:.2f} (over the owner's limit). Send it as a stock count for the owner to approve.")
