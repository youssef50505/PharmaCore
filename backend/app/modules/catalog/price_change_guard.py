"""How far one edit may move a selling price, and the refusal when it moves further.

Medicines in Egypt are priced by the state, so a jump from 80.00 to 320.00 in one call is not a rounding slip: it is
the shelf price the next customer is charged. The catalogue import has carried this limit since it was written
(`max_price_change_pct` with the explicit `allow_large_price_changes` switch), but the medicine form's own PUT had no
limit at all, so the import could be walked around in two clicks (#1969, #1973). Both paths now read one number: the
`max_price_change_pct` setting, 25% unless the owner sets another.

The limit is a percentage of the old selling price. When there is no old price to measure from (0.00), the move has no
percentage at all, and "no percentage" is not "small change" - it needs the same explicit approval, because a guard
whose reference can be missing must refuse rather than pass (#1969).
"""
from decimal import Decimal, InvalidOperation
from typing import Optional

from app.core.errors import ApiError
from app.shared.services import D, money_float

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
    # The screen draws the refusal itself: the two prices, the percentage the move is and the limit it broke are
    # fields, not a sentence to parse, and the Arabic sentence rides along so the dialog is not English inside an
    # Arabic screen (#2315 follow-up).
    fields = {
        "old_price": money_float(old_value),
        "new_price": money_float(new_value),
        "limit_pct": money_float(limit),
    }
    if pct is None:
        raise ApiError(
            422, "price_change_needs_approval",
            f"The selling price is {money_float(old_value):.2f}, so this move to {money_float(new_value):.2f} has no "
            f"percentage to measure; the limit is {_pct_text(limit)}. Confirm the new price to save it.",
            detail_ar=(f"سعر البيع الحالي {money_float(old_value):.2f}، فمفيش نسبة تتقاس عليها. الحد المسموح "
                       f"{_pct_text(limit)}. أكّد السعر الجديد عشان يتحفظ."),
            extra={**fields, "pct": None},
        )
    if abs(pct) > limit:
        raise ApiError(
            422, "price_change_needs_approval",
            f"Changing the selling price from {money_float(old_value):.2f} to {money_float(new_value):.2f} is "
            f"{pct:+.1f}%, above the {_pct_text(limit)} limit. Confirm the new price to save it.",
            detail_ar=(f"سعر البيع بيتغيّر من {money_float(old_value):.2f} لـ {money_float(new_value):.2f}، "
                       f"وده {pct:+.1f}% والحد المسموح {_pct_text(limit)}. أكّد السعر الجديد عشان يتحفظ."),
            extra={**fields, "pct": round(float(pct), 1)},
        )
    return pct
