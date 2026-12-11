"""When does a manual stock increase need the owner's approval? (#1972)

A shelf correction is the one way stock appears with no document behind it, so a large manual increase is the move
worth a second pair of eyes. One limit, owner-settable: `stock_increase_limit_pct`, the increase as a percent of the
quantity the batch holds right now. A percentage rather than a fixed unit count because a hundred boxes is nothing on
a fast mover and everything on a slow one - the same number then reads correctly on both. 0 turns the limit off.

There is no default limit. A fresh install, and every shop that never opened this setting, has none: the mechanism
ships switched off and the number is the owner's decision, because a guard that starts refusing a pharmacist's
increase on a shop that never asked for one is a behaviour change nobody chose.

A batch holding nothing has no percentage to take, so any increase on it is over the limit: stock appearing on an
empty card is exactly the case worth reviewing.

Only manual increases pass through here. A purchase receipt, a customer return, a branch transfer and an approved
stock count each carry their own document and book their own way; the limit never touches them.
"""
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.permissions import has_role
from app.models import User
from app.shared.services import D, get_settings_dict


def limit_pct(settings: dict) -> Optional[Decimal]:
    """The owner's limit as a percent of the quantity on hand, or None when he has not set one.

    Absent, empty, or unreadable all mean no limit: the guard exists to carry out a decision the owner made, not to
    make one for him."""
    raw = settings.get("stock_increase_limit_pct")
    if raw in (None, ""):
        return None
    try:
        return max(Decimal("0"), Decimal(str(raw)))
    except Exception:
        return None


def assess(db: Session, batch, quantity: int) -> dict:
    """The increase, the shelf it lands on, and whether it is over the owner's limit."""
    pct = limit_pct(get_settings_dict(db))
    current = D(batch.quantity or 0)
    increase = D(quantity)
    over = bool(pct) and increase * 100 > current * pct
    return {
        "current_quantity": float(current),
        "new_quantity": float(current + increase),
        "increase": float(increase),
        "increase_pct": float((increase * 100 / current).quantize(Decimal("0.01"))) if current else None,
        "limit_pct": None if pct is None else float(pct),
        "over_limit": over,
    }


def assess_shelf(db: Session, baseline: int, quantity: int) -> dict:
    """The same assessment against the medicine's whole shelf instead of one batch (#2298).

    A new lot and an increase on an existing lot are the same shelf jump, so the door that opens a lot cannot be the
    one door the limit does not see.
    """
    pct = limit_pct(get_settings_dict(db))
    current = D(baseline or 0)
    increase = D(quantity)
    over = bool(pct) and increase * 100 > current * pct
    return {
        "current_quantity": float(current),
        "new_quantity": float(current + increase),
        "increase": float(increase),
        "increase_pct": float((increase * 100 / current).quantize(Decimal("0.01"))) if current else None,
        "limit_pct": None if pct is None else float(pct),
        "over_limit": over,
    }


def refuse_if_needed_for_shelf(db: Session, user: User, baseline: int, quantity: int,
                               allow_large: bool = False) -> dict:
    """`refuse_if_needed`, with the medicine's shelf as the baseline and the same two refusals."""
    a = assess_shelf(db, baseline, quantity)
    if a["over_limit"] and not has_role(user, "admin"):
        if allow_large:
            raise ApiError(
                403,
                "stock_increase_needs_owner",
                f"زيادة {a['increase']:.0f} على رصيد {a['current_quantity']:.0f} أكبر من الحد ({a['limit_pct']:.0f}%)، "
                f"والموافقة عليها للمالك بس. "
                f"(An increase over the owner's {a['limit_pct']:.0f}% limit can only be approved by the owner.)",
            )
        raise ApiError(
            422,
            "stock_increase_needs_approval",
            f"زيادة {a['increase']:.0f} على رصيد {a['current_quantity']:.0f} أكبر من الحد ({a['limit_pct']:.0f}%). "
            f"الزيادة اللي من غير مستند محتاجة موافقة المالك. "
            f"(Adding {a['increase']:.0f} to {a['current_quantity']:.0f} is over the owner's "
            f"{a['limit_pct']:.0f}% limit for stock with no document behind it; the owner has to approve it.)",
        )
    return a


def refuse_if_needed(db: Session, user: User, batch, quantity: int, allow_large: bool = False) -> dict:
    """The assessment, and the refusal when the increase is over the limit. Nothing is written on a refusal.

    The owner is never held back. His own over-limit increase goes through and leaves the review line naming him, and
    the flag means nothing to him: a guard that stops an owner correcting his own stock is a guard that gets switched
    off, and what #1972 is about is a pharmacist adding stock, not the owner fixing a shelf.

    Everyone else is refused over the limit, in the two shapes the price limit already uses: without the explicit flag
    the request is incomplete and answers 422; with the flag it is a permission problem and answers 403, because the
    approval is the owner's to give."""
    a = assess(db, batch, quantity)
    if a["over_limit"] and not has_role(user, "admin"):
        if allow_large:
            raise ApiError(
                403,
                "stock_increase_needs_owner",
                f"زيادة {a['increase']:.0f} على رصيد {a['current_quantity']:.0f} أكبر من الحد ({a['limit_pct']:.0f}%)، "
                f"والموافقة عليها للمالك بس. "
                f"(An increase over the owner's {a['limit_pct']:.0f}% limit can only be approved by the owner.)",
            )
        raise ApiError(
            422,
            "stock_increase_needs_approval",
            f"زيادة {a['increase']:.0f} على رصيد {a['current_quantity']:.0f} أكبر من الحد ({a['limit_pct']:.0f}%). "
            f"الزيادة اليدوية الكبيرة محتاجة موافقة المالك. "
            f"(Adding {a['increase']:.0f} to {a['current_quantity']:.0f} is over the owner's "
            f"{a['limit_pct']:.0f}% limit for a manual increase; the owner has to approve it.)",
        )
    return a
