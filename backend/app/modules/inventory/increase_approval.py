"""When does a manual stock increase need the owner's approval? (#1972)

A shelf correction is the one way stock appears with no document behind it, so a large manual increase is the move
worth a second pair of eyes. One limit, owner-settable: `stock_increase_limit_pct`, the increase as a percent of the
quantity the batch holds right now (default 50). A percentage rather than a fixed unit count because a hundred boxes
is nothing on a fast mover and everything on a slow one - the same number then reads correctly on both. 0 turns the
limit off.

The quantity the limit reads is the medicine's stock in the branch, not the chosen batch's own row: a batch can be
empty while the branch is well stocked, and adding two boxes to an empty lot is then an ordinary correction, not stock
appearing from nowhere. A medicine with no stock in the branch at all has no percentage to take, so any increase on it
is over the limit - that is the case worth reviewing.

Only manual increases pass through here. A purchase receipt, a customer return, a branch transfer and an approved
stock count each carry their own document and book their own way; the limit never touches them.
"""
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.permissions import has_role
from app.models import MedicineBatch, User
from app.shared.services import D, get_settings_dict

DEFAULT_LIMIT_PCT = Decimal("50")


def limit_pct(settings: dict) -> Decimal:
    """The owner's limit, as a percent of the quantity on hand; the default applies until it is set."""
    raw = settings.get("stock_increase_limit_pct")
    if raw in (None, ""):
        return DEFAULT_LIMIT_PCT
    try:
        return max(Decimal("0"), Decimal(str(raw)))
    except Exception:
        return DEFAULT_LIMIT_PCT


def assess(db: Session, batch, quantity: int) -> dict:
    """The increase, the shelf it lands on, and whether it is over the owner's limit."""
    pct = limit_pct(get_settings_dict(db))
    # the shelf this increase lands on is the medicine's, not the batch's: an empty lot inside a stocked branch is a
    # correction, an increase on a medicine the branch does not carry at all is stock out of nowhere (#1972)
    current = D(db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0))
                .filter(MedicineBatch.medicine_id == batch.medicine_id,
                        MedicineBatch.branch_id == batch.branch_id).scalar() or 0)
    increase = D(quantity)
    over = bool(pct) and increase * 100 > current * pct
    return {
        "current_quantity": float(current),
        "new_quantity": float(current + increase),
        "increase": float(increase),
        "increase_pct": float((increase * 100 / current).quantize(Decimal("0.01"))) if current else None,
        "limit_pct": float(pct),
        "over_limit": over,
    }


def refuse_if_needed(db: Session, user: User, batch, quantity: int, allow_large: bool = False) -> dict:
    """The assessment, and the refusal when the increase is over the limit. Nothing is written on a refusal.

    Two refusals, the shape the price limit already uses: without the explicit flag the request is incomplete and
    answers 422 whoever sends it; with the flag and not the owner it is a permission problem and answers 403. The
    owner's own over-limit increase needs the flag too, so the review line can say he approved it."""
    a = assess(db, batch, quantity)
    if a["over_limit"] and not allow_large:
        raise ApiError(
            422,
            "stock_increase_needs_approval",
            f"زيادة {a['increase']:.0f} على رصيد {a['current_quantity']:.0f} أكبر من الحد ({a['limit_pct']:.0f}%). "
            f"الزيادة اليدوية الكبيرة محتاجة موافقة المالك. "
            f"(Adding {a['increase']:.0f} to {a['current_quantity']:.0f} is over the owner's "
            f"{a['limit_pct']:.0f}% limit for a manual increase; the owner has to approve it.)",
        )
    if a["over_limit"] and not has_role(user, "admin"):
        raise ApiError(
            403,
            "stock_increase_needs_owner",
            f"زيادة {a['increase']:.0f} على رصيد {a['current_quantity']:.0f} أكبر من الحد ({a['limit_pct']:.0f}%)، "
            f"والموافقة عليها للمالك بس. "
            f"(An increase over the owner's {a['limit_pct']:.0f}% limit can only be approved by the owner.)",
        )
    return a
