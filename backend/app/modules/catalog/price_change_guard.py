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
from app.shared.services import D, money_float, money_round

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


def apply(db, med, new_price, *, approved: bool, source: str, user=None, settings: Optional[dict] = None,
          run=None, effective_date=None, rule: str = "") -> Optional[object]:
    """Move one medicine's selling price - the only way it may move, whoever is writing it.

    The guard used to be a call inside the medicine form, so it protected one code path and any other writer of
    `Medicine.selling_price` walked around it by construction: the catalogue import and the purchase receipt both
    moved a price with no limit and no trace (#1939 follow-up, measured 100.00 -> 320.00 with zero rows in
    `medicine_price_history`). The rule belongs to the field, not to a route.

    Raises the same two refusals the form raises, so there is one message per refusal:
      * 403 `price_change_needs_owner` when `approved` and the approver is not the owner;
      * 422 `price_change_needs_approval` when the move is past the limit and not approved.
    Writes the history row itself whenever the price actually changes, so a caller cannot change a price without a
    trace, and returns that row (None when the price did not move) - a caller that reports the move to the screen
    reports the row that was actually written, not a number it assembled on its own.
    """
    from app.core.permissions import has_role
    from app.models import MedicinePriceHistory

    if not source:
        # A move with no origin cannot be audited, and an audited price is the whole point: refuse rather than write.
        raise ValueError("price_change_guard.apply needs a source (form, receive, csv_import, import)")

    if approved and not has_role(user, "admin"):
        # A switch any caller can flip is not an approval: past the limit, the owner is the one who says yes.
        raise ApiError(403, "price_change_needs_owner",
                       "Only the owner can approve a selling-price change past the limit.")
    if settings is None:
        from app.modules.platform.settings_service import get_settings_dict
        settings = get_settings_dict(db)
    pct = check(med.selling_price, new_price, limit=limit_pct(settings), approved=approved)
    old_value, new_value = D(med.selling_price), money_round(D(new_price))
    row = None
    if old_value != new_value:
        row = MedicinePriceHistory(
            medicine_id=med.id, field="selling_price", old_value=money_float(old_value),
            new_value=money_float(new_value), rule=rule or "", run_id=getattr(run, "id", None),
            effective_date=effective_date, user_id=getattr(user, "id", None), source=source)
        db.add(row)
        med.selling_price = money_float(new_value)
    return row


def apply_to_batch(db, batch, new_price, *, approved: bool, source: str, user=None, reference=None,
                   settings: Optional[dict] = None, run=None, effective_date=None, rule: str = "",
                   copy: bool = False) -> Optional[object]:
    """Move one batch's selling price - the same rule, the same refusals and the same trace as `apply`.

    A batch price is what the till charges when the shop runs `pricing_policy=batch_price`, so it is a selling price
    like the medicine's default one and it answers to the same limit (#2385: a pharmacist added a lot at 400.00 on a
    medicine priced 68.00, the sale charged 400.00, and `medicine_price_history` stayed empty).

    `reference` is what the move is measured from when the batch has no price of its own yet: a new lot enters at the
    medicine's price, so a lot cannot slip past the limit by arriving with a price instead of changing one.

    `copy` marks a write that is not the lot's own price decision: the number is the medicine's official price being
    copied onto a lot that was priced above it (the catalogue import pulls lots down when an official price falls).
    A copy is recorded, never measured. The guard is a guard on a NEW price entering the shelf, and the value being
    copied has already been through its own check on the medicine in the same run; measuring it again would refuse an
    import over a number nobody chose for that lot, which is the shape that gets a guard deleted.
    """
    from app.core.permissions import has_role
    from app.models import MedicinePriceHistory

    if not source:
        # Same rule as apply(): a move with no origin cannot be audited.
        raise ValueError("price_change_guard.apply_to_batch needs a source (batch, receive)")

    if approved and not has_role(user, "admin"):
        raise ApiError(403, "price_change_needs_owner",
                       "Only the owner can approve a selling-price change past the limit.")
    old = batch.selling_price if batch.selling_price is not None else reference
    if not copy:
        if settings is None:
            from app.modules.platform.settings_service import get_settings_dict
            settings = get_settings_dict(db)
        check(old, new_price, limit=limit_pct(settings), approved=approved)
    old_value = None if old is None else D(old)
    new_value = money_round(D(new_price))
    row = None
    if old_value != new_value:
        row = MedicinePriceHistory(
            medicine_id=batch.medicine_id, batch_id=batch.id, field="batch_selling_price",
            old_value=None if old_value is None else money_float(old_value), new_value=money_float(new_value),
            rule=rule or "", run_id=getattr(run, "id", None), effective_date=effective_date,
            user_id=getattr(user, "id", None), source=source)
        db.add(row)
        batch.selling_price = money_float(new_value)
    return row
