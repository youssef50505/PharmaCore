"""One door for stock appearing on a shelf with no document behind it (#2298).

`stock_increase_limit_pct` was enforced on one route: the manual stock screen. The same balance grows from three
other doors - a new batch (`POST /api/medicines/batches`), the Add-medicine CSV importer, and the catalogue importer -
and none of them asked. Measured on `1c9e63a0`: a batch of 5,000 units answered 200 and put 250,000.00 of stock on
the shelf, a CSV row of 4,000 answered 200 and put 200,000.00, both with no approval and no review line, while the
manual screen refused 51 units on a shelf of 100 with 422.

So the guard is not a property of a route any more. `increase_stock` is the only place that raises a batch's quantity
on behalf of a person, and the routes call it. A route that writes the quantity itself is the bug this file exists to
prevent, and `tests/test_stock_increase_gate_2298.py` fails when one appears.

What is deliberately not here: a purchase receipt, a customer return, a branch transfer and an approved stock count
each carry a document that already says what arrived and book their own movement and cost. They keep doing that; the
inventory test lists them by name so the list is a decision, not an oversight.
"""
from typing import Optional

from sqlalchemy import func, update
from sqlalchemy.orm import Session

from app.core import clock
from app.core.security import log_audit
from app.models import Medicine, MedicineBatch, StockMovement, User
from app.modules.inventory import increase_approval
from app.shared.services import D, ledger_row, movement_cost


def units_on_hand(db: Session, medicine_id: int, branch_id: int) -> int:
    """What the branch already holds of this medicine, across every live batch.

    The baseline for the limit is the medicine's shelf, not one batch: 5,000 units arriving as a new lot is the same
    shelf jump as 5,000 units arriving on the lot already there, and the old guard only ever saw the second.
    """
    total = (db.query(func.coalesce(func.sum(MedicineBatch.quantity), 0))
             .filter(MedicineBatch.medicine_id == medicine_id,
                     MedicineBatch.branch_id == branch_id,
                     MedicineBatch.status == "active")
             .scalar())
    return int(D(total or 0))


def refuse_over_shelf(db: Session, user: User, medicine: Medicine, branch_id: int, quantity: int,
                      allow_large: bool = False) -> dict:
    """The owner's limit, measured on the medicine's whole shelf. Nothing is written here.

    A route that has to build its own batch row (a supplier, a manufacture date, a price) still asks this before it
    writes: the rule lives in one place even when the row does not.
    """
    return increase_approval.refuse_if_needed_for_shelf(
        db, user, units_on_hand(db, medicine.id, branch_id), int(quantity or 0), allow_large=allow_large)


def increase_stock(db: Session, *, user: User, medicine: Medicine, branch_id: int, quantity: int,
                   source: str, batch: Optional[MedicineBatch] = None, batch_number: Optional[str] = None,
                   expiry_date=None, purchase_price=None, reference_type: Optional[str] = None,
                   reference_id: Optional[int] = None, reason: Optional[str] = None,
                   allow_large: bool = False) -> MedicineBatch:
    """Put `quantity` more units on the shelf, through the owner's limit, the movement and the review line.

    `source` names the door in the audit trail (`batch_create`, `csv_import`, `catalog_import`). `batch` is the lot to
    grow when the caller already found it; without one a lot is opened with the fields given.

    A refusal happens before anything is written, so the balance is exactly what it was.
    """
    quantity = int(quantity or 0)
    if quantity <= 0:
        raise ValueError("increase_stock is for a positive increase; a decrease has its own path")

    verdict = refuse_over_shelf(db, user, medicine, branch_id, quantity, allow_large=allow_large)

    if batch is None:
        batch = MedicineBatch(
            medicine_id=medicine.id,
            branch_id=branch_id,
            batch_number=batch_number,
            expiry_date=expiry_date,
            quantity=quantity,
            initial_quantity=quantity,
            purchase_price=medicine.purchase_price if purchase_price is None else purchase_price,
            # a lot enters at the medicine's own price: a copy, never a price from thin air, and any price of its own
            # has to enter through price_change_guard (tests/test_selling_price_has_one_writer.py)
            selling_price=medicine.selling_price,
            # a lot whose printed expiry is already past is stored expired, with the warning the importer raises:
            # the catalogue import moves an existing shop in and must not hide that box on the shelf (#1462)
            status="expired" if expiry_date and expiry_date <= clock.today() else "active",
        )
        db.add(batch)
        db.flush()
    else:
        # add in SQL, not on the object: a sale committed between this caller's read and its write would otherwise be
        # overwritten with an absolute number
        db.execute(
            update(MedicineBatch)
            .where(MedicineBatch.id == batch.id)
            .values(quantity=MedicineBatch.quantity + quantity,
                    initial_quantity=MedicineBatch.initial_quantity + quantity)
        )

    db.add(StockMovement(
        medicine_id=medicine.id,
        batch_id=batch.id,
        branch_id=branch_id,
        movement_type="adjustment_in",
        reference_type=reference_type,
        reference_id=reference_id,
        reason=reason or f"Stock in from {source}",
        user_id=user.id,
        **ledger_row(medicine, quantity),
        **movement_cost(medicine.purchase_price or 0.0, medicine),
    ))

    review_line(db, user, batch, verdict, source)
    return batch


def review_line(db: Session, user: User, batch: MedicineBatch, verdict: dict, source: str) -> None:
    """The line an owner reads when the shelf moved without a document: which door, how much, and from what.

    Written by every door, including the one that builds its own batch row, so the review list does not depend on
    which screen the stock came through.
    """
    if not verdict or not verdict.get("over_limit"):
        return
    log_audit(
        db,
        "STOCK_INCREASE_OVER_LIMIT",
        "batch",
        str(batch.id),
        f"{source} increase on batch {batch.batch_number}: {verdict['current_quantity']:.0f} -> "
        f"{verdict['new_quantity']:.0f} units (+{verdict['increase']:.0f}, over the "
        f"{verdict['limit_pct']:.0f}% limit, approved above it)",
        user=user,
        severity="warning",
    )
