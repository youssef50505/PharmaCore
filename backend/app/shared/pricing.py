"""The one door every write to a medicine's selling price goes through.

Medicines in Egypt are priced by the state, so a jump from 100.00 to 320.00 in one call is not a rounding slip: it is
the shelf price the next customer is charged. The limit has lived here since the catalogue import was written
(`max_price_change_pct` with the explicit `allow_large_price_changes` switch) and the medicine form's own PUT was
taught to read it (#1969, #1973). Two doors were left open: the CSV import and receiving a purchase order both wrote
`medicine.selling_price` directly, so the same +220% went through with a 200 and left no row in
`medicine_price_history`.

A guard on the field, not on the gateway: every write calls `set_selling_price`, so a third door cannot appear without
this function, and the history row is written by the same call that moves the number - the two cannot drift apart.
"""
from decimal import Decimal, InvalidOperation
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.models import Medicine, MedicinePriceHistory, User
from app.shared.services import D, get_settings_dict, money_float

SETTING_KEY = "max_price_change_pct"
DEFAULT_LIMIT_PCT = Decimal("25")
MIN_LIMIT_PCT, MAX_LIMIT_PCT = 1, 1000  # the range the import form has always accepted


def limit_pct(settings: dict) -> Decimal:
    """The owner's limit, read from the settings table. An unusable value falls back to 25% rather than to no limit."""
    raw = (settings or {}).get(SETTING_KEY)
    if raw in (None, ""):
        return DEFAULT_LIMIT_PCT
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return DEFAULT_LIMIT_PCT
    if not value.is_finite() or value <= 0:
        return DEFAULT_LIMIT_PCT
    return value


def change_pct(old, new) -> Optional[Decimal]:
    """How far `new` moves from `old`, in percent. None when there is no old price to measure from."""
    old_value, new_value = D(old), D(new)
    if old_value <= 0:
        return None
    return (new_value - old_value) * 100 / old_value


def _pct_text(pct: Decimal) -> str:
    """The limit as the owner would say it: 25%, not 25.0%."""
    return f"{pct.quantize(Decimal('0.1')).normalize():f}%"


def check(old, new, *, limit: Decimal, approved: bool) -> Optional[Decimal]:
    """Refuse a selling-price move past the limit unless the request carries the explicit approval.

    Returns the percentage the move is (None when there is no old price to measure from), so the caller can write the
    same number into the review line it records.
    """
    old_value, new_value = D(old), D(new)
    pct = change_pct(old_value, new_value)
    if old_value == new_value or approved:
        return pct
    if pct is None:
        raise ApiError(
            422, "price_change_needs_approval",
            f"The selling price is {money_float(old_value):.2f}, so this move to {money_float(new_value):.2f} has no "
            f"percentage to measure; the limit is {_pct_text(limit)}. Confirm the new price to save it.",
        )
    if abs(pct) > limit:
        raise ApiError(
            422, "price_change_needs_approval",
            f"Changing the selling price from {money_float(old_value):.2f} to {money_float(new_value):.2f} is "
            f"{pct:+.1f}%, above the {_pct_text(limit)} limit. Confirm the new price to save it.",
        )
    return pct


def set_selling_price(db: Session, medicine: Medicine, new_price, *, user: Optional[User] = None,
                      approved: bool = False, rule: str = "manual", run_id: Optional[int] = None,
                      settings: Optional[dict] = None, effective_date=None) -> Decimal:
    """Move a medicine's selling price, or refuse the move, and record the change in `medicine_price_history`.

    Every path that writes a selling price calls this: the medicine form (rule="manual"), the catalogue import
    (rule="import") and receiving a purchase order (rule="purchase"). A price that does not move writes nothing -
    re-importing the same file must not fill the history with rows that say nothing changed.
    """
    old_value, new_value = D(medicine.selling_price or 0), D(new_price)
    if old_value == new_value:
        return old_value
    limit = limit_pct(settings if settings is not None else get_settings_dict(db))
    check(old_value, new_value, limit=limit, approved=approved)
    db.add(MedicinePriceHistory(
        medicine_id=medicine.id, field="selling_price",
        old_value=money_float(old_value), new_value=money_float(new_value),
        rule=rule, run_id=run_id, effective_date=effective_date or clock.today(),
        user_id=getattr(user, "id", None),
    ))
    medicine.selling_price = money_float(new_value)
    return new_value
