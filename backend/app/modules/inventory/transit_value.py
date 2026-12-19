"""What the goods on a transfer are worth while they are on the road (#2516).

A transfer moves stock out of the source batch at ship time and writes it into a batch at the destination only on
receipt, so in between the goods exist in no batch row at all. The ledger knows that: `transfer_out` and
`transfer_in` net to nothing (see MOVEMENT_LEDGER_OUTCOME in app/modules/finance/ledger.py), so 1200 keeps carrying
the value the whole time. Every figure built from batch rows alone therefore reads low by exactly the value in
flight, and a pharmacist tying the stock valuation to the balance sheet mid-transfer finds money missing with
nothing on any screen to explain it.

One function answers "what is on the road" so the valuation, the inventory report and the transfers screen cannot
answer it three different ways.
"""
from decimal import Decimal
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from app.models import StockTransfer
from app.shared.pack_cost import tablets_per_box
from app.shared.services import D


def in_transit_stock(db: Session, branch_id: Optional[int] = None) -> dict:
    """The goods shipped but not yet received: how many transfers, how many boxes, and what they cost.

    `units` is a box equivalent, the same unit the valuation counts stock on hand in: a tablet transfer is that
    share of its medicine's box. `cost_value` prices each line at the purchase price it was shipped at, which is the
    value the source batch carried and the value 1200 still holds.
    """
    query = (
        db.query(StockTransfer)
        .options(joinedload(StockTransfer.lines), joinedload(StockTransfer.medicine))
        .filter(StockTransfer.status == "in_transit")
    )
    if branch_id:
        # a transfer in flight between this branch and another is this branch's stock either way: the value has
        # not left the pharmacy and it is on its way to or from here
        query = query.filter(
            (StockTransfer.from_branch_id == branch_id) | (StockTransfer.to_branch_id == branch_id)
        )
    transfers = 0
    units = Decimal("0")
    cost = Decimal("0")
    for t in query.all():
        transfers += 1
        pack = tablets_per_box(t.medicine) if t.medicine is not None else 1
        for ln in t.lines:
            boxes = D(ln.quantity) if (t.unit or "box") == "box" else D(ln.quantity) / D(pack or 1)
            units += boxes
            cost += boxes * D(ln.purchase_price or 0)
    return {"transfers": transfers, "units": units, "cost_value": cost}


def in_transit_lines(db: Session, branch_id: Optional[int] = None) -> list:
    """The same goods one transfer line at a time, for a report that prints a row each."""
    query = (
        db.query(StockTransfer)
        .options(
            joinedload(StockTransfer.lines), joinedload(StockTransfer.medicine),
            joinedload(StockTransfer.from_branch), joinedload(StockTransfer.to_branch),
        )
        .filter(StockTransfer.status == "in_transit")
        .order_by(StockTransfer.id.asc())
    )
    if branch_id:
        query = query.filter(
            (StockTransfer.from_branch_id == branch_id) | (StockTransfer.to_branch_id == branch_id)
        )
    out = []
    for t in query.all():
        pack = tablets_per_box(t.medicine) if t.medicine is not None else 1
        for ln in t.lines:
            boxes = D(ln.quantity) if (t.unit or "box") == "box" else D(ln.quantity) / D(pack or 1)
            out.append({
                "transfer": t,
                "line": ln,
                "boxes": boxes,
                "cost_value": boxes * D(ln.purchase_price or 0),
            })
    return out
