"""Return invoices (rules, queries, transactions; the HTTP routes are in `api/returns.py`): give back some or all of the items of a sale.

Every return puts the stock back, pays back the money (the same way the sale was paid)
and is counted in the shift figures and the employee report. Delivery cannot make returns.
"""
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional
from sqlalchemy import func, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.core.errors import ApiError, clean_idempotency_key
from app.modules.eptts import service as eptts_service
from app.core.database import WRITE_LOCK
from app.models import (
    BatchRecall,
    BatchRecallItem,
    Branch,
    Customer,
    Medicine,
    MedicineBatch,
    Sale,
    SaleClaim,
    SaleItem,
    Shift,
    ReturnApprovalRequest,
    SaleReturn,
    SaleReturnItem,
    StockMovement,
    User,
)
from app.core.permissions import has_role, is_owner
from app.schemas import ReturnInvoiceCreate, SaleReturnCreate
from app.core.security import in_own_branch, log_audit
from app.shared.document_identity import SALE_RETURN, freeze_identity, paper_identity, shop_blocks
from app.shared.values import gross_by_line, money_for_column, paid_by_line, refund_gross_for_net, refund_tax as refund_tax_of
from app.shared.services import (D, money_float, money_round, movement_cost, restore_tablets,
                                 tablets_per_box, unit_size)
from app.modules.pos import insurance_service
from app.modules.pos.shift_lifecycle import open_shift_for
from app.modules.pos.delivery_service import expected_cash, remitted_total
from app.modules.pos.shift_read_model import (
    cash_out_threshold, credit_down_payment, debt_cancelled, debt_paid_allocation, return_rails, split_return_rails,
)

# admin, shift manager (counts as pharmacist), pharmacist and assistant (counts as cashier)
RETURN_ROLES = ["admin", "pharmacist", "cashier"]


def require_open_shift(db: Session, branch_id: int, current_user: User):
    """Money handed back comes out of a drawer, so a refund or return needs an open shift, like a sale does.
    A branch with several drawers gives the one this user works in."""
    try:
        return open_shift_for(db, branch_id, current_user, lock=True)  # same close race as a sale: the row lock serializes against shift close
    except ApiError as exc:
        if exc.code == "shift_required":
            raise ApiError(
                409, "shift_required",
                "افتح وردية على الفرع قبل ما تسجل مرتجع أو ترجيع كاش. "
                "(Open a shift for this branch before recording a refund or return.)",
            )
        raise


def _refund_drawer(db: Session, branch_id: int, *people):
    """The drawer the money leaves: the approver's own open drawer when they have one (they are the one handing the
    cash over), then the requester's, then the branch's only open drawer. With several drawers and neither of them
    working in one, nothing can be paid out, and the owner is told the way out instead of the till's own wording."""
    for person in people:
        if person is None:
            continue
        try:
            return open_shift_for(db, branch_id, person, lock=True)
        except ApiError as exc:
            if exc.code in ("shift_required", "shift_ambiguous"):
                continue  # this person has no drawer of their own here; try the next one
            raise
    raise ApiError(
        409, "shift_required",
        "الكاش لازم يخرج من درج. افتح وردية على درج، أو اقفل الدرج الزيادة، وبعدين وافق على المرتجع تاني. "
        "(Cash has to come out of a drawer: open a shift on a drawer, or close the extra drawers, then approve the "
        "return again.)",
    )


def unremitted_delivery_cash(db: Session, sale_id: int, collected) -> Decimal:
    """Cash the driver collected on this invoice and has not handed over yet: it is in nobody's drawer."""
    from app.models import DeliveryRemittance
    remitted = sum((D(r.amount) for r in db.query(DeliveryRemittance).filter(DeliveryRemittance.sale_id == sale_id).all()), Decimal("0"))
    return max(Decimal("0"), D(collected or 0) - remitted)


def refuse_unremitted_delivery_cash(db: Session, sale) -> None:
    """A pay-at-the-door invoice is refunded from a drawer, so the driver has to hand his cash over first."""
    if getattr(sale, "cash_at_door", False) and unremitted_delivery_cash(db, sale.id, sale.delivery_collected) > 0:
                raise ApiError(
            409,
            "delivery_cash_not_remitted",
            "الكاش اللي مع السواق لسه ما اتورّدش للدرج: سجّل توريد كاش السواق في الدرج الأول، وبعدين اعمل الاسترداد. "
            "(The driver still holds this delivery's cash. Take his handover into the drawer first, then refund.)"
        )


def refuse_while_with_driver(order_type: Optional[str], delivery_status: Optional[str]) -> None:
    """Goods that left with the driver are not on the shelf: they cannot go back to stock until the delivery is closed.

    A delivery order is refundable once the driver reports it delivered or failed (the goods are back); while it is out
    for delivery the stock is physically with the driver, so a refund would put phantom boxes on the shelf."""
    if (order_type or "") == "delivery" and (delivery_status or "") == "out_for_delivery":
                raise ApiError(
            409,
            "delivery_in_progress",
            "البضاعة مع السواق في الطريق: علّم التسليم تم أو فشل قبل ما ترجّعها للمخزن. "
            "(The goods are out with the driver. Mark the delivery delivered or failed before returning them.)"
        )


def _line_pack(line) -> tuple:
    """The pack the line was sold under: (tablets per box, tablets per strip), (0, 0) when it was not recorded.

    A pharmacy corrects a pack size (a supplier changes the pack, or a wrong one is fixed), and every invoice
    already closed under the old pack must keep its own arithmetic: the money side of a return is a share of the
    tablets that line stands for, so the divisor has to come from the line, not from the medicine as it is today."""
    if line is None:
        return 0, 0
    return int(getattr(line, "tablets_per_box", 0) or 0), int(getattr(line, "tablets_per_strip", 0) or 0)


def _unit_tablets(med, unit: str, line=None) -> int:
    """Tablets in one selling unit. The line's own pack wins; a catalogue that changed under an old row falls back
    to a whole box."""
    unit = unit or "box"
    tpb, tps = _line_pack(line)
    if tpb > 0:
        strips = tpb // max(1, tps or 1)
        if unit == "box":
            return tpb
        if unit == "strip" and strips > 1:
            return max(1, tps)
        if unit == "tablet" and tpb > 1:
            return 1
        # a unit that pack was not sold in: the live medicine decides, so it can refuse
    if med is None:
        return 1
    try:
        return unit_size(med, unit)
    except ValueError:
        return max(1, tpb or tablets_per_box(med))


_UNIT_AR = {"box": "العلبة", "strip": "الشريط", "tablet": "القرص"}


def _sold_units_ar(med) -> str:
    """The units this medicine is sold in, in the words the cashier reads on the refusal (#2368)."""
    units = ["box"]
    if (med.strips_per_box or 1) > 1:
        units.append("strip")
    if tablets_per_box(med) > 1:
        units.append("tablet")
    return " أو ب".join(_UNIT_AR[unit] for unit in units)


def require_unit_size(med, unit: str) -> int:
    """Tablets in one selling unit, refused as a named error when the medicine is not sold in that unit (#2368).

    `unit_size` keeps raising a bare ValueError on purpose: seven callers catch it to answer with a partial row
    instead of failing (a held line, a recall count, a line's own cost share, a unit size off an old row). Turning
    it into an ApiError inside the shared function would move the refusal into all of them; the refusal belongs at
    the API boundary, where a request can be told no and the reader can be told what to ask for instead.
    """
    try:
        return unit_size(med, unit)
    except ValueError:
        raise ApiError(400, "unit_not_sold",
                       f"{med.name_en}: الصنف ده مبيتباعش ب{_UNIT_AR.get(unit, unit)}، "
                       f"اتباعه ب{_sold_units_ar(med)}.")


def _sold_units(med) -> str:
    """The units this medicine is actually sold in, for a refusal the cashier can act on."""
    units = ["box"]
    if (med.strips_per_box or 1) > 1:
        units.append("strip")
    if tablets_per_box(med) > 1:
        units.append("tablet")
    return " or ".join(units)


def _requested_unit_tablets(med, unit: str, name: str, line=None) -> int:
    """Tablets in one unit the customer is handing back. A unit this medicine is not sold in is refused: reading
    one strip of a box-only medicine as a whole box would refund the whole pack and take a box back into stock.
    The pack the line was sold under decides, so a later pack correction cannot shrink or grow what comes back."""
    tpb, tps = _line_pack(line)
    if tpb > 0:
        strips = tpb // max(1, tps or 1)
        if unit == "box":
            return tpb
        if unit == "strip":
            if strips > 1:
                return max(1, tps)
            raise ApiError(400, "return_unit_invalid",
                           f"{name}: this line was sold by the box, not by the strip. Hand it back in box or tablet.")
        if unit == "tablet":
            return 1
    if med is None:
        return 1
    try:
        return unit_size(med, unit)
    except ValueError:
        raise ApiError(400, "return_unit_invalid",
                       f"{name}: this medicine is not sold by {unit}. Hand it back in {_sold_units(med)}.")


def returned_so_far(db: Session, sale_item_id: int) -> tuple:
    """What has already come back off this invoice line, counted in the line's own unit.

    A customer can hand back part of a box as strips or tablets, and those rows are stored in the unit they
    were returned in. Counting them as if they were whole boxes would let the same tablets come back twice."""
    item = db.query(SaleItem).filter(SaleItem.id == sale_item_id).first()
    rows = db.query(SaleReturnItem.quantity, SaleReturnItem.unit, SaleReturnItem.amount).filter(
        SaleReturnItem.sale_item_id == sale_item_id).all()
    amount = sum((D(r[2]) for r in rows), Decimal("0"))
    if item is None:
        return sum(r[0] for r in rows), amount
    med = db.query(Medicine).filter(Medicine.id == item.medicine_id).first()
    line_size = _unit_tablets(med, item.unit or "box", item)
    # tablets first, one division at the end: adding 1/3 of a box three times in decimal lands a hair under the
    # line (0.999...), so a box of three strips returned one strip at a time never counted as fully back.
    tabs = 0
    for quantity, unit, _amount in rows:
        tabs += int(quantity) * _unit_tablets(med, unit or item.unit or "box", item)
    qty = Decimal(tabs) / Decimal(line_size)
    return qty, amount


def _freeze_return_identity(db: Session, ret: SaleReturn) -> None:
    """Freeze the identity this voucher prints, inside the transaction that books the return (#2109).

    A return receipt is a paper the customer keeps, and it printed live settings: a March return reprinted in July
    showed July's tax number on it. The row is written the way the sale receipt's row is (#2245), so the voucher and
    the sale it reverses are both read from what was stored rather than from today's Settings.
    """
    from app.shared.services import get_settings_dict  # local import: shared services imports pos
    freeze_identity(db, SALE_RETURN, ret.id, get_settings_dict(db), db.get(Branch, ret.branch_id))


def _return_shop_blocks(db: Session, rets: list) -> dict:
    """{return id: block} for these returns, one identity query and one settings read."""
    from app.shared.services import get_settings_dict  # local import: shared services imports pos
    return shop_blocks(db, SALE_RETURN, rets, get_settings_dict(db))


def _serialize_return(r: SaleReturn, shop: Optional[dict] = None) -> dict:
    # the tax the return hands back: the returned lines' own tax, the same figure accounting.refund_effects books.
    # An exempt line carries none, so returning it hands back no VAT even when the rest of the bill carried 14%
    # (a sale from before the per-line columns has no line tax and keeps the pro-rated rule inside refund_tax_of).
    refund_tax = refund_tax_of(r, r.sale)
    return {
        "id": r.id,
        "sale_id": r.sale_id,
        "customer_id": getattr(r, "customer_id", None),
        "invoice_number": r.sale.invoice_number if r.sale else "",
        "return_number": f"RET-{r.id:05d}",
        # the identity the voucher prints: the row frozen when this return was booked (#2109)
        "shop": shop,
        "branch_id": r.branch_id,
        "user_id": r.user_id,
        "user_name_en": r.user.full_name_en if r.user else "",
        "user_name_ar": r.user.full_name_ar if r.user else "",
        "refund_method": r.refund_method,
        "rails": ({m: money_float(v) for m, v in rails.items()} if (rails := return_rails(r)) is not None else None),
        "refund_amount": r.refund_amount,
        "tax_amount": money_float(refund_tax),
        "net_amount": money_float(D(r.refund_amount) - refund_tax),
        "debt_part": r.debt_part,
        "company_part": r.company_part or 0,
        "reason": r.reason,
        "created_at": r.created_at.isoformat(),
        "items": [
            {
                "sale_item_id": i.sale_item_id,
                "medicine_id": i.medicine_id,
                "medicine_name_en": i.medicine.name_en if i.medicine else "",
                "medicine_name_ar": i.medicine.name_ar if i.medicine else "",
                "unit": i.unit or "box",
                "unit_price": i.unit_price,
                "quantity": i.quantity,
                "amount": i.amount,
                # what the goods came back in; NULL on a row written before the column, which was restocked (#2014)
                "condition": i.condition or "sellable",
            }
            for i in r.items
        ],
    }


def _line_weights(sale: Sale) -> dict:
    """One rule for spreading a bill over its lines, read from `gross_by_line` so a return and a report can never
    split the same bill two ways (#1939)."""
    return gross_by_line(sale)


def _paid_share_of_line(sale: Sale, it, lines_sum: Optional[Decimal] = None) -> Decimal:
    """What the customer actually paid for one line: the invoice total spread over its lines by their gross.

    `total_amount` already carries the invoice discount and the tax, so a line's share of a refund is a share of what
    was paid for it, not of its bare line total. This is deliberately not a recomputation: a line sold before the
    per-line VAT columns (#1683) has no treatment snapshot, and multiplying it by today's shop rate would refund a
    tax the customer never paid. The sale's own stored figures are the only authority here - do not "fix" this into a
    rate read."""
    weights = _line_weights(sale)
    total = D(sale.total_amount)
    if lines_sum is None:
        lines_sum = sum(weights.values(), Decimal("0"))
    if lines_sum <= 0:
        return Decimal("0")
    return money_round(total * weights.get(it.id, Decimal("0")) / lines_sum)


def _paid_share_for_quantity(sale: Sale, it, tablets: int) -> Decimal:
    """What the customer paid for this many tablets of one sale line: its share of the invoice total, pro-rated.

    The invoice-linked route refunds exactly this figure (`_plan_sale_refund`), so a return entered without the
    invoice can never hand back more than the same return made with it (#2159)."""
    full = _paid_share_of_line(sale, it)
    med = getattr(it, "medicine", None)
    size = 1 if med is None else _unit_tablets(med, getattr(it, "unit", None) or "box", it)
    line_tabs = int(it.quantity) * size
    if line_tabs <= 0 or tablets >= line_tabs:
        return full
    return money_round(full * D(tablets) / D(line_tabs))


def _medicine_tax_rate(settings: dict, med: Medicine) -> Decimal:
    """The VAT rate a medicine is charged at: the shop's own setting, and nothing at all for a medicine the catalogue
    carries as exempt or zero-rated. Read here, at the one place a refund is priced, so the till does not have to
    know the rate and cannot pick its own."""
    if (getattr(med, "tax_treatment", None) or "shop") != "shop":
        return Decimal("0")
    try:
        return D(settings.get("tax_rate", "0") or "0") / Decimal("100")
    except Exception:
        return Decimal("0")


def _plan_sale_refund(db: Session, sale: Sale, wanted: dict) -> list:
    """Check every wanted line first and return [(sale item, quantity, refund amount)].

    `wanted` maps a sale item id to what is coming back: a bare quantity in the line's own unit, or a list of
    (unit, quantity) pairs when the customer hands back part of a box as strips or tablets. The refund is the
    line's share of what was actually paid, pro-rated to the tablets returned, so a discounted, taxed line gives
    back exactly its share. What the customer paid (total_amount) already has the invoice discount and the tax in
    it, so each line is refunded by its share of the invoice total, not by its bare line total."""
    items_by_id = {it.id: it for it in sale.items}
    lines_sum = sum(_line_weights(sale).values(), Decimal("0"))
    paid_total = D(sale.total_amount)
    meds: dict = {}

    def med_of(it):
        mid = getattr(it, "medicine_id", None)
        if mid is None:
            return None
        if mid not in meds:
            meds[mid] = db.query(Medicine).filter(Medicine.id == mid).first()
        return meds[mid]

    def size_of(it, unit: str) -> int:
        med = med_of(it)
        return 1 if med is None else _unit_tablets(med, unit or (getattr(it, "unit", None) or "box"), it)

    def requests_of(value) -> list:
        if isinstance(value, (int, Decimal)):
            return [("", int(value))]
        out = []
        for entry in value:
            if isinstance(entry, (int, Decimal)):
                out.append(("", int(entry)))
            else:
                unit, qty = entry
                out.append(((unit or "").strip().lower(), int(qty)))
        return out

    def full_refund_of(it) -> Decimal:
        # a share of what the customer actually paid, pro-rated by the line's gross (net plus its own VAT)
        return _paid_share_of_line(sale, it, lines_sum)

    already = sum((D(r.refund_amount) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == sale.id).all()), Decimal("0"))
    remaining = max(Decimal("0"), paid_total - already)
    plan = []
    left_after = {}
    for item_id, value in wanted.items():
        it = items_by_id.get(item_id)
        if not it:
            raise ApiError(400, "return_item_not_on_invoice", "Item does not belong to this invoice.")
        line_unit = getattr(it, "unit", None) or "box"
        line_size = size_of(it, line_unit)
        line_tabs = int(it.quantity) * line_size
        done_qty, done_amount = returned_so_far(db, it.id)
        done_tabs = int((D(done_qty) * D(line_size)).to_integral_value(rounding=ROUND_HALF_UP))
        full = full_refund_of(it)
        for unit, qty in requests_of(value):
            unit = unit or line_unit
            if unit not in ("box", "strip", "tablet"):
                raise ApiError(400, "return_unit_invalid", f"{it.medicine_name_en}: a return is in boxes, strips or tablets.")
            tabs = qty * _requested_unit_tablets(med_of(it), unit, it.medicine_name_en, it)
            left_tabs = line_tabs - done_tabs
            if tabs > left_tabs:
                raise ApiError(400, "return_quantity_exceeds",
                               f"Cannot return {tabs} tablets of {it.medicine_name_en}: only {left_tabs} left to return.")
            if tabs == left_tabs:
                amount = full - done_amount  # the last piece takes the rounding rest
            else:
                amount = money_round(full * D(tabs) / D(line_tabs))
            # Rounding each unit or line independently must never pay more than
            # either the remaining line allocation or the remaining invoice total.
            amount = min(max(Decimal("0"), amount), max(Decimal("0"), full - done_amount), remaining)
            plan.append((it, unit, qty, amount))
            done_tabs += tabs
            done_amount += amount
            remaining -= amount
        left_after[it.id] = line_tabs - done_tabs
    for it in sale.items:
        if it.id in left_after:
            continue
        line_size = size_of(it, getattr(it, "unit", None) or "box")
        done = int((D(returned_so_far(db, it.id)[0]) * D(line_size)).to_integral_value(rounding=ROUND_HALF_UP))
        left_after[it.id] = int(it.quantity) * line_size - done

    # when this return gives back the very last piece, the sum of all returns must equal what was paid
    if all(v <= 0 for v in left_after.values()) and plan:
        it0, u0, q0, a0 = plan[-1]
        plan[-1] = (it0, u0, q0, a0 + remaining)
    return plan


def _quarantining_recall(db: Session, medicine_id: int, batch_number: str):
    """The recall that holds this lot in quarantine, or None: an open recall on the lot, or the lot's latest closed
    recall when it was closed with "keep". Units that come back under that lot join the quarantine."""
    from app.modules.inventory.recall_service import is_recalled
    lot = (batch_number or "").strip().lower()
    recall = None
    if is_recalled(db, medicine_id, batch_number):
        recall = db.query(BatchRecall).filter(
            BatchRecall.status == "open", BatchRecall.medicine_id == medicine_id,
            func.lower(BatchRecall.batch_number) == lot,
        ).first()
    if recall is None:
        # A recall closed with "keep" leaves the lot in quarantine, so units that come back later join that
        # quarantine too, documented on the recall that holds the lot. A later "release" makes the lot sellable.
        closed = db.query(BatchRecall).filter(
            BatchRecall.status == "closed", BatchRecall.medicine_id == medicine_id,
            func.lower(BatchRecall.batch_number) == lot,
        ).order_by(BatchRecall.id.desc()).first()
        if closed is not None and closed.close_action == "keep":
            recall = closed
    return recall


def _receiving_batch_for_closed_lot(db: Session, rb: MedicineBatch, qty: int, loose: int = 0) -> MedicineBatch:
    """The batch the item was sold from went back to the supplier or to disposal since the sale: it stays
    closed (pouring into it would hide live stock in a dead row), so the returned units land in a sibling
    row of the same lot - quarantined when an open recall covers the lot or the lot's latest closed recall
    kept it in quarantine, sellable stock otherwise."""
    recall = _quarantining_recall(db, rb.medicine_id, rb.batch_number)
    status = "recalled" if recall else "active"
    same_lot = (
        MedicineBatch.medicine_id == rb.medicine_id, MedicineBatch.branch_id == rb.branch_id,
        MedicineBatch.batch_number == rb.batch_number, MedicineBatch.expiry_date == rb.expiry_date,
        MedicineBatch.status == status,  # never pour stock into the closed batch itself
    )
    target = (
        db.query(MedicineBatch)
        .filter(*same_lot)
        .with_for_update()
        .populate_existing()  # the caller computes absolute quantity/loose_units from this read
        .first()
    )
    if target is None:
        target = MedicineBatch(
            medicine_id=rb.medicine_id, branch_id=rb.branch_id, supplier_id=rb.supplier_id,
            purchase_order_id=rb.purchase_order_id, batch_number=rb.batch_number,
            manufacture_date=rb.manufacture_date, expiry_date=rb.expiry_date,
            quantity=0, loose_units=0, initial_quantity=0,
            purchase_price=rb.purchase_price, selling_price=rb.selling_price, status=status,
        )
        db.add(target)
        try:
            with db.begin_nested():  # savepoint: losing this race must not sink the whole return
                db.flush()
        except IntegrityError:
            # another worker opened the same sibling lot first (the unique active-lot index fired) and committed:
            # take that row, locked and fresh, so the caller's absolute restore builds on the final values
            db.expunge(target)  # the pending insert stays queued otherwise and re-fails at commit
            target = db.query(MedicineBatch).filter(*same_lot).with_for_update().populate_existing().one()
    if recall:
        item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == recall.id, BatchRecallItem.batch_id == target.id).first()
        if item is None:
            db.add(BatchRecallItem(recall_id=recall.id, batch_id=target.id, branch_id=target.branch_id,
                                   quantity=qty, loose_units=loose))
        else:
            # SQL-side add: a concurrent return into the same quarantine row must not be overwritten with a stale absolute
            # number. Tablets are kept apart from whole units, so a strip never lands in a box count.
            db.execute(update(BatchRecallItem).where(BatchRecallItem.id == item.id).values(
                quantity=BatchRecallItem.quantity + qty, loose_units=BatchRecallItem.loose_units + loose))
    return target


def _refund_box_cost(db, it, batch_id):
    """The box cost a refunded line goes back into the books at: the batch it returns to, else the medicine's price.

    SaleItem.unit_cost is not filled at sale time, so reading it left refund movements at zero cost while the stock they
    put back had a price; the batch the stock lands in is where that price lives."""
    batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first() if batch_id else None
    if batch is not None and batch.purchase_price is not None:
        return batch.purchase_price
    # no batch to read it off (a seeded or legacy line): the medicine's own purchase price is the box price
    mid = getattr(it, "medicine_id", None)
    med = db.query(Medicine).filter(Medicine.id == mid).first() if mid is not None else None
    return med.purchase_price if med is not None and med.purchase_price is not None else 0


def _put_sale_item_back(db: Session, it, qty: int, unit: str = "") -> Optional[int]:
    """Return the quantity to the batch the item was sold from.

    A whole unit goes back the way the line was sold. Anything short of a whole unit goes back as loose tablets
    in the same batch, never as a whole box, so stock never counts tablets that are still with the customer.
    Returns the batch that actually received the units, so the refund movement names the right row."""
    if not it.batch_id:
        return None
    line_unit = it.unit or "box"
    unit = unit or line_unit
    rm = db.query(Medicine).filter(Medicine.id == it.medicine_id).first()
    tablets = qty * _unit_tablets(rm, unit, it)
    # lock + repopulate: restore_tablets computes the absolute quantity/loose_units from this read, so a
    # concurrent sale or receipt committed since the transaction's snapshot must be seen, not overwritten
    rb = db.query(MedicineBatch).filter(MedicineBatch.id == it.batch_id).with_for_update().populate_existing().first()
    if rb is None:
        return None
    partial = unit != line_unit
    # A batch row holds whole boxes of the pack the medicine has TODAY - it carries no pack of its own - while
    # `tablets` is what physically left the shelf under the pack this line was sold at. Once the pharmacy corrects
    # the pack size, a box back is no longer a box of today's stock: ten tablets sold as a one-tablet box cannot
    # come back as twenty-four. The units go back in tablets, so the shelf and the refund movement agree.
    line_pack = _line_pack(it)[0]
    today_pack = max(1, tablets_per_box(rm)) if rm is not None else max(1, line_pack or 1)
    repacked = bool(line_pack) and line_pack != today_pack
    loose_back = partial or repacked
    target = rb if rb.status not in ("disposed", "returned") else _receiving_batch_for_closed_lot(
        db, rb, 0 if loose_back else qty, loose=tablets if loose_back else 0)
    if loose_back or line_unit == "tablet":
        restore_tablets(target, tablets, today_pack, db=db)
    else:
        db.execute(update(MedicineBatch).where(MedicineBatch.id == target.id).values(quantity=MedicineBatch.quantity + qty))
    return target.id


def _points_share(points, before: Decimal, after: Decimal, total: Decimal) -> int:
    """Points that belong to the part of the invoice refunded by this return. The share is rounded on the running total, so
    many small returns add up to exactly the points of the invoice (no drift) and the last piece takes the rest."""
    points = int(points or 0)
    if points <= 0 or total <= 0:
        return 0

    def upto(amount: Decimal) -> int:
        if amount >= total:
            return points
        return int((D(points) * amount / total).to_integral_value(rounding=ROUND_HALF_UP))

    return upto(after) - upto(before)


def _requested_lines(payload) -> set:
    """The lines the counter is asking for right now, in the shape a written return stores them."""
    return {(line.medicine_id, line.unit or "box", line.quantity) for line in payload.items}


def _requested_sale_lines(payload) -> list:
    """The invoice lines the counter is asking to come back, in the shape the written return stores them.

    A line that names no unit comes back in the invoice line's own unit, so an empty unit here means "whatever the
    invoice line is", not a unit of its own.
    """
    return [((line.unit or "").strip().lower(), int(line.quantity), line.sale_item_id) for line in payload.items]


RETURN_CONDITIONS = ("sellable", "damaged", "expired", "opened")


def _conditions(payload, key) -> dict:
    """What condition each returned line came back in, keyed by the line's `key` (a sale item id, or a medicine id on
    the invoice-less route). Refused when absent or unknown (#2014): the field's whole job is to stop a returned unit
    going back onto the sellable shelf by default, so a missing answer cannot be read as "sellable"."""
    out: dict = {}
    for line in payload.items:
        raw = (getattr(line, "condition", "") or "").strip().lower()
        if not raw:
            raise ApiError(400, "return_condition_required",
                           "Say what condition the goods came back in: sellable, damaged, expired or opened. "
                           "قول حالة الصنف الراجع: سليم، مفتوح، تالف، منتهي.")
        if raw not in RETURN_CONDITIONS:
            raise ApiError(400, "return_condition_invalid",
                           "A return line's condition is sellable, damaged, expired or opened. "
                           "حالة الصنف الراجع لازم تكون: سليم، مفتوح، تالف، منتهي.")
        ident = key(line)
        if out.get(ident, raw) != raw:
            raise ApiError(400, "return_condition_conflict",
                           "One returned line cannot come back in two conditions; split it into two returns. "
                           "السطر الواحد مينفعش يرجع بحالتين؛ اعملهم مرتجعين.")
        out[ident] = raw
    return out


def _same_sale_lines(written, requested) -> bool:
    """Whether the return already written is the return this body asks for, line for line."""
    stored = [((item.unit or "box").strip().lower(), int(item.quantity), item.sale_item_id) for item in written]
    if len(stored) != len(requested):
        return False
    unmatched = list(stored)
    for unit, quantity, sale_item_id in requested:
        for index, (stored_unit, stored_quantity, stored_item_id) in enumerate(unmatched):
            if stored_item_id == sale_item_id and stored_quantity == quantity and (unit == "" or unit == stored_unit):
                del unmatched[index]
                break
        else:
            return False
    return True


def _replay(db: Session, key: Optional[str], sale_id: Optional[int], wanted: Optional[set] = None,
            requested_sale_lines: Optional[list] = None) -> Optional[dict]:
    """The return already written under this idempotency key, so a retried submit answers the same instead of refunding twice.

    The key is a promise about one request. When the body under it names another invoice or asks for other lines, the
    answer is 422: a replay would hand the counter a document for a return it did not ask for. Two shapes, one per
    route: `wanted` is the invoice-less route's lines by medicine, `requested_sale_lines` the invoice route's lines by
    sale item.
    """
    if not key:
        return None
    prior = db.query(SaleReturn).filter(SaleReturn.idempotency_key == key).first()
    if prior is None:
        return None
    if prior.sale_id != sale_id:
        raise ApiError(422, "idempotency_key_reused", "This idempotency key was used for a different return.")
    if wanted is not None and {(item.medicine_id, item.unit, item.quantity) for item in prior.items} != wanted:
        raise ApiError(422, "idempotency_key_reused", "This idempotency key was used for a different return.")
    if requested_sale_lines is not None and not _same_sale_lines(prior.items, requested_sale_lines):
        raise ApiError(422, "idempotency_key_reused", "This idempotency key was used for a different return.")
    return _serialize_return(prior, shop=_return_shop_blocks(db, [prior])[prior.id])


def _wanted_lines(payload: SaleReturnCreate) -> dict:
    """What the counter asked to come back, keyed by sale item: the unit and quantity of each line."""
    wanted: dict = {}
    for line in payload.items:
        if line.quantity <= 0:
            raise ApiError(400, "return_quantity_invalid", "A return line needs at least one unit.")
        unit = (getattr(line, "unit", "") or "").strip().lower()
        if unit not in ("", "box", "strip", "tablet"):
            raise ApiError(400, "return_unit_invalid", "A return is in boxes, strips or tablets.")
        wanted.setdefault(line.sale_item_id, []).append((unit, int(line.quantity)))
    return wanted


def _return_rails(db: Session, sale: Sale, refund_total: Decimal, company_part: Decimal, refunded_before: Decimal):
    """How this return goes back per rail on a split-tender sale, allocated on the net already returned before it
    (None when the sale paid one way and its own method applies)."""
    prior_company = sum((D(r.company_part or 0) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == sale.id).all()), Decimal("0"))
    return split_return_rails(sale, refund_total, company_part, refunded_before - prior_company)


def _return_debt_part(db: Session, sale: Sale, refund_total: Decimal, alloc: Optional[Decimal] = None,
                      exclude_return_id: Optional[int] = None) -> Decimal:
    """The part of a refund that cancels debt instead of leaving the drawer: the still-unpaid remainder of a credit
    sale (or of a short door collection). Debt the customer already paid is not cancelled - it comes back as cash."""
    if not sale.customer_id or D(sale.total_amount) <= 0:
        return Decimal("0")
    if not (sale.payment_method == "credit" or getattr(sale, "cash_at_door", False)):
        return Decimal("0")
    if sale.payment_method == "credit":
        open_debt = max(Decimal("0"), D(sale.total_amount) - credit_down_payment(sale))
    else:
        open_debt = max(Decimal("0"), expected_cash(sale, net_returns=False) - D(sale.delivery_collected or 0))
    open_debt = max(Decimal("0"), open_debt - debt_cancelled(db, sale, exclude_return_id=exclude_return_id))
    if alloc is None:
        alloc = debt_paid_allocation(db, sale, exclude_return_id=exclude_return_id)
    return min(refund_total, max(Decimal("0"), open_debt - alloc))


def _named_customer(db: Session, customer_id: Optional[int]) -> Optional[Customer]:
    """The customer an invoice-less return came from, row-locked, or None for a walk-in return.

    Locked here, right after the drawer: the same order sales, refunds, payments and remittances take the two rows,
    so a return and a debt payment on the same customer cannot deadlock each other."""
    if customer_id is None:
        return None
    # one line on purpose: the lock pin in tests/test_customer_row_lock.py reads every customer read on its own line
    customer = db.query(Customer).filter(Customer.id == customer_id).with_for_update().populate_existing().first()
    if customer is None:
        raise ApiError(404, "customer_not_found",
                       "العميل ده مش موجود. اختار العميل تاني أو سجّل المرتجع من غير عميل. "
                       "(That customer does not exist. Pick the customer again, or record the return without one.)")
    return customer


def _settle_against_balance(customer: Optional[Customer], total: Decimal) -> Decimal:
    """How much of a return pays off the customer's unpaid balance instead of leaving the drawer (#1711).

    A customer who owes money and brings goods back has not paid for those goods: handing them cash for the return
    pays twice and leaves the debt standing. So the balance is settled first, and only what is left over is paid out
    by the chosen method. Never more than the balance and never more than the return."""
    if customer is None or total <= 0:
        return Decimal("0")
    return money_round(min(total, max(Decimal("0"), D(customer.debt_balance))))


def _limit_for_owner(db: Session, current_user: User, approved_by: Optional[User], refund_value: Decimal,
                     cash_out: Decimal) -> Optional[Decimal]:
    """The owner's return limit, when this return must wait for the owner: the limit if the return's value or the cash
    that leaves the drawer is above it and neither the owner nor the owner's approval is behind it, else None. Both
    return routes ask this one question, so the limit means the same thing on the invoice and without one.

    The limit is on the return's whole value (#2041): cancelling a customer's debt gives up money exactly as cash does,
    and a 268.00 credit return that paid 68.00 out of the drawer and cancelled 200.00 of debt ran with no request
    against a 200.00 limit, because only the drawer leg was measured. The cash figure stays a trigger of its own - it is
    what the drawer has to find today - and the owner is shown both, so he signs what actually leaves."""
    threshold = cash_out_threshold(db)
    if approved_by is not None or threshold <= 0 or is_owner(current_user):
        return None
    if refund_value > threshold or cash_out > threshold:
        return threshold
    return None


def _refuse_unhonoured_method(asked: Optional[str], used: str, rails: Optional[dict]) -> None:
    """A client that names a refund method gets that method or a refusal, never a 200 that dropped it. The method
    follows the invoice: a split invoice goes back on the rails it was paid on, any other on the one it was paid by."""
    asked = (asked or "").strip().lower()
    if not asked:
        return
    allowed = set(rails) if rails else {used}
    if asked in allowed:
        return
    words_ar = {"cash": "كاش", "card": "كارت", "instapay": "إنستاباي", "wallet": "محفظة", "credit": "آجل"}
    use = " / ".join(sorted(allowed))
    use_ar = " / ".join(words_ar.get(m, m) for m in sorted(allowed))
    raise ApiError(
        400, "return_method_not_honoured",
        f"المرتجع ده مينفعش يرجع {words_ar.get(asked, asked)}: الفاتورة بترجع {use_ar}. ابعت الطريقة دي أو متبعتش طريقة. "
        f"(This return cannot be paid back by {asked}: the invoice goes back by {use}. Send that method or none.)",
    )


def create_return(db: Session, current_user: User, sale_id: int, payload: SaleReturnCreate, idem_key: Optional[str] = None,
                  approved_by: Optional[User] = None, approved_cash: Optional[Decimal] = None,
                  approved_refund_value: Optional[Decimal] = None) -> dict:
    """Give back items of one sale.

    Above the owner's limit a non-owner's return waits for the owner as a pending request, like the invoice-less
    route. The limit is on the return's whole value, with the cash that leaves the drawer as a second check (#2041):
    the insurer's part never leaves the drawer and the part that cancels a customer's debt is money given up all the
    same. `approved_by`, `approved_cash` and `approved_refund_value` come only from the approval path."""
    key = clean_idempotency_key(idem_key, payload.idempotency_key)
    with WRITE_LOCK:
        replay = _replay(db, key, sale_id, requested_sale_lines=_requested_sale_lines(payload))
        if replay is not None:
            return replay
        sale = (
            db.query(Sale)
            .options(joinedload(Sale.items))
            .filter(Sale.id == sale_id)
            .first()
        )
        if not sale:
            raise ApiError(404, "sale_not_found", "Sale not found.")
        if not in_own_branch(current_user, sale.branch_id):
            raise ApiError(404, "sale_not_found", "Sale not found.")  # another branch's invoice is not visible to staff
        if sale.status != "completed":
            raise ApiError(400, "sale_not_completed", "Only completed sales can have returns.")
        refuse_while_with_driver(sale.order_type, sale.delivery_status)
        refuse_unremitted_delivery_cash(db, sale)
        try:
            refund_shift = (_refund_drawer(db, sale.branch_id, approved_by, current_user) if approved_by is not None
                            else require_open_shift(db, sale.branch_id, current_user))
        except ApiError as exc:
            # The drawer that took the money is in the sale's branch, and this user works in another one: opening a
            # shift here would not help, so say where the refund has to be made instead (#1726).
            if exc.code == "shift_required" and current_user.branch_id and sale.branch_id != current_user.branch_id:
                raise ApiError(409, "return_wrong_branch",
                               "return_wrong_branch: this sale was made in another branch. The refund has to come "
                               "out of the drawer that took the money, in that branch.")
            raise

        # The money moves today, so today's month is the one that has to be open. A return recorded into a closed
        # month used to change that month's ledger silently, while every other money path refuses with 409
        # `period_closed` (purchases, the drawer, payroll, advances, expenses, opening balances). The guard is on the
        # day of the movement, not on the invoice's day: a sale from a closed month can still be returned today.
        from app.modules.finance.period_close import assert_expense_day_open  # local: finance.ledger imports this module
        today = clock.today()
        assert_expense_day_open(db, today,
                                f"The accounting month {today.year:04d}-{today.month:02d} of this return is closed. "
                                f"The owner can reopen it to record the return.")

        conditions = _conditions(payload, lambda line: line.sale_item_id)
        plan = _plan_sale_refund(db, sale, _wanted_lines(payload))

        refund_total = sum((a for *_, a in plan), Decimal("0"))
        refunded_before = sum((D(r.refund_amount) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == sale.id).all()), Decimal("0"))
        # what leaves the drawer: the refund less the insurer's part and the debt this return cancels (read-only here)
        debt_before = Decimal("0")
        if sale.customer_id and D(sale.total_amount) > 0 and (sale.payment_method == "credit" or getattr(sale, "cash_at_door", False)):
            debt_before = _return_debt_part(db, sale, refund_total, alloc=debt_paid_allocation(db, sale))
        cash_out = money_round(refund_total - insurance_service.company_part_of_return(sale, refund_total, refunded_before) - debt_before)
        threshold = _limit_for_owner(db, current_user, approved_by, refund_total, cash_out)
        if threshold is not None:
            request = ReturnApprovalRequest(
                branch_id=sale.branch_id, shift_id=refund_shift.id if refund_shift is not None else None,
                sale_id=sale.id, refund_method=sale.payment_method or "cash",
                reason=(payload.reason or "")[:255],
                lines=json.dumps([line.model_dump(mode="json") for line in payload.items]),
                total=money_for_column(ReturnApprovalRequest.total, cash_out),
                refund_value=money_for_column(ReturnApprovalRequest.refund_value, refund_total),
                debt_cancelled=money_for_column(ReturnApprovalRequest.debt_cancelled, debt_before),
                requested_by=current_user.id, status="pending", created_at=clock.now(),
            )
            db.add(request)
            db.flush()
            log_audit(db, "RETURN_APPROVAL_REQUESTED", "return_approval_request", str(request.id),
                      f"Return of {money_float(refund_total):.2f} EGP on invoice {sale.invoice_number} is above "
                      f"{threshold:.2f} ({money_float(cash_out):.2f} out of the drawer, "
                      f"{money_float(debt_before):.2f} cancels debt); waiting for the owner.", user=current_user, severity="warning")
            db.commit()
            return {"pending": True, "request_id": request.id, "total": money_float(cash_out),
                    "refund_value": money_float(refund_total), "debt_cancelled": money_float(debt_before),
                    "threshold": money_float(threshold)}
        if approved_refund_value is not None and refund_total != approved_refund_value:
            log_audit(db, "RETURN_APPROVAL_BLOCKED", "sale", str(sale.id),
                      f"Owner approval refused: approved for a return worth {money_float(approved_refund_value):.2f} EGP, "
                      f"it is worth {money_float(refund_total):.2f} now. Nothing was paid.", user=approved_by, severity="warning")
            db.commit()
            raise ApiError(
                409, "return_request_amount_changed",
                f"المرتجع ده اتوافق عليه بقيمة {money_float(approved_refund_value):.2f} جنيه، لكنه دلوقتي "
                f"{money_float(refund_total):.2f} جنيه، فمفيش أي فلوس اتحركت. ارفضه واطلب مرتجع جديد. "
                f"(This return was approved for {money_float(approved_refund_value):.2f} EGP but is worth "
                f"{money_float(refund_total):.2f} now, so nothing was paid. Reject it and ask for a fresh return.)",
            )
        if approved_by is not None and approved_cash is not None and cash_out != approved_cash:
            log_audit(db, "RETURN_APPROVAL_BLOCKED", "sale", str(sale.id),
                      f"Owner approval refused: approved at {money_float(approved_cash):.2f} EGP out of the drawer, the return "
                      f"takes {money_float(cash_out):.2f} EGP now. Nothing was paid.", user=approved_by, severity="warning")
            db.commit()
            raise ApiError(
                409, "return_request_amount_changed",
                f"المرتجع ده اتوافق عليه بمبلغ {money_float(approved_cash):.2f} جنيه من الدرج، لكنه دلوقتي "
                f"{money_float(cash_out):.2f} جنيه، فمفيش أي فلوس اتحركت. ارفضه واطلب مرتجع جديد. "
                f"(This return was approved at {money_float(approved_cash):.2f} EGP out of the drawer but takes "
                f"{money_float(cash_out):.2f} EGP now, so nothing was paid. Reject it and ask for a fresh return.)",
            )
        company_part = insurance_service.reverse_for_return(sale, refund_total, refunded_before)  # the insurer's share of this refund
        ret = SaleReturn(
            sale_id=sale.id,
            branch_id=sale.branch_id,
            shift_id=refund_shift.id,
            user_id=current_user.id,
            refund_method=sale.payment_method or "cash",
            refund_amount=money_for_column(SaleReturn.refund_amount, refund_total),
            company_part=money_for_column(SaleReturn.company_part, company_part),
            reason=(payload.reason or "")[:255],
            idempotency_key=key,
        )
        rails = _return_rails(db, sale, refund_total, company_part, refunded_before)
        if rails:
            ret.rails = json.dumps(rails)
            ret.refund_method = max(rails, key=lambda m: rails[m])  # the label of the biggest rail; the split is in rails
        _refuse_unhonoured_method(payload.refund_method, ret.refund_method, rails)
        db.add(ret)
        try:
            db.flush()
        except IntegrityError:  # two workers with the same key: the unique index let one through, the other replays it
            db.rollback()
            replay = _replay(db, key, sale_id, requested_sale_lines=_requested_sale_lines(payload))
            if replay is None:
                raise
            return replay
        _freeze_return_identity(db, ret)

        meds: dict = {}

        def _med_of(item):
            mid = getattr(item, "medicine_id", None)
            if mid is None:
                return None
            if mid not in meds:
                meds[mid] = db.query(Medicine).filter(Medicine.id == mid).first()
            return meds[mid]

        for it, unit, qty, amount in plan:
            unit = unit or (it.unit or "box")
            condition = conditions.get(it.id, "sellable")
            # The price of the unit that came back, not the sale line's stored price: that one is the line's basis
            # (the tablet price on a strip sale, the box price on a box sale), so a returned strip printed 1.52 or
            # 36.50 against a refund of 18.25. The refund per returned unit is the money actually handed back.
            per_unit = (D(amount) / D(qty)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if qty else D(amount)
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=it.id, medicine_id=it.medicine_id, batch_id=it.batch_id,
                                  unit=unit, unit_price=money_for_column(SaleReturnItem.unit_price, per_unit), quantity=qty, amount=money_for_column(SaleReturnItem.amount, amount),
                                  paid_share=money_for_column(SaleReturnItem.paid_share, _paid_share_of_line(sale, it)),
                                  condition=condition))
            # Only goods that came back sellable go back onto the shelf. A damaged, expired or opened unit is refunded
            # and never re-enters stock: the shelf figure does not rise and no refund movement is written, so the
            # ledger leaves that unit's cost where the sale put it instead of crediting inventory for goods that are
            # gone (#2014). The condition on the line is the record of where they went.
            if condition == "sellable":
                receiving_batch_id = _put_sale_item_back(db, it, qty, unit)
                # the ledger counts tablets: whatever came back is converted by its unit's size under the pack the line
                # was sold with (the same size the money side uses)
                moved = qty * _unit_tablets(_med_of(it), unit, it)
                db.add(
                    StockMovement(
                        medicine_id=it.medicine_id,
                        batch_id=receiving_batch_id or it.batch_id,
                        branch_id=sale.branch_id,
                        movement_type="refund",
                        quantity_change=moved,
                        units_per_box=_line_pack(it)[0] or tablets_per_box(_med_of(it)),
                        **movement_cost(_refund_box_cost(db, it, receiving_batch_id), _med_of(it)),
                        reference_type="RETURN",
                        reference_id=ret.id,
                        reason=f"Return on {sale.invoice_number}",
                        user_id=current_user.id,
                    )
                )

        # customer: take back a share of the points, lower the debt on credit sales and short door collections
        if sale.customer_id:
            # row lock + fresh read: points/debt are written as absolute values below, and a concurrent
            # debt payment locks this row too - an unlocked or session-cached read loses its update
            cust = db.query(Customer).filter(Customer.id == sale.customer_id).with_for_update().populate_existing().first()
            if cust and D(sale.total_amount) > 0:
                # points follow the money: the earned ones are taken back and the redeemed ones given back in the same proportion
                total = D(sale.total_amount)
                lost_points = _points_share(sale.loyalty_points_earned, refunded_before, refunded_before + refund_total, total)
                back_points = _points_share(sale.loyalty_points_redeemed, refunded_before, refunded_before + refund_total, total)
                is_debt_sale = sale.payment_method == "credit" or getattr(sale, "cash_at_door", False)
                # one allocation run serves the points clawback and the debt/cash split below
                alloc = debt_paid_allocation(db, sale, exclude_return_id=ret.id) if is_debt_sale else Decimal("0")
                paid_points = 0
                if sale.payment_method == "credit":
                    paid_points = int(alloc // Decimal("20"))
                elif getattr(sale, "cash_at_door", False):
                    paid_points = int((remitted_total(db, sale) + alloc) // Decimal("20"))
                if paid_points:
                    # points earned on money actually paid (debt payments, remitted door cash) go back with it
                    lost_points += _points_share(paid_points, refunded_before, refunded_before + refund_total, total)
                cust.loyalty_points = max(0, cust.loyalty_points - lost_points + back_points)
                if is_debt_sale:
                    # paid-then-returned: debt payments the customer already made come back as cash; only the
                    # still-unpaid remainder cancels debt. The split is stored on the return so later payments
                    # cannot move past drawer figures.
                    debt_part = _return_debt_part(db, sale, refund_total, alloc=alloc, exclude_return_id=ret.id)
                    ret.debt_part = money_float(debt_part)
                    # debt_part also marks the door cash that never reached the drawer, but only a delivered-short order
                    # put a debt on the customer: a failed/cancelled one must not reduce an unrelated debt
                    owes = sale.payment_method == "credit" or sale.delivery_status == "delivered"
                    if debt_part > 0 and owes:
                        cust.debt_balance = money_float(max(Decimal("0"), D(cust.debt_balance) - debt_part))

        # everything given back: the invoice counts as refunded
        db.flush()
        all_back = all(returned_so_far(db, it.id)[0] >= it.quantity for it in sale.items)
        # packs scanned on a line that is now fully back are free again, and EDA hears of the return
        eptts_service.record_return(db, sale.id, sale_item_ids=[it.id for it in sale.items if returned_so_far(db, it.id)[0] >= it.quantity], commit=False)
        if all_back:
            sale.status = "refunded"

        log_audit(
            db,
            "SALE_RETURN",
            "sale",
            str(sale.id),
            f"Return of {money_float(refund_total):.2f} EGP on invoice {sale.invoice_number}" + (" (all items back)" if all_back else ""),
            user=current_user,
            severity="warning",
        )
        db.commit()
        db.refresh(ret)
        # the return's e-receipt UUID is decided here, so the voucher prints the one ETA will receive (#1837)
        from app.modules.finance.einvoice_queue import enqueue_return_receipt_quietly
        enqueue_return_receipt_quietly(db, ret)
        return _serialize_return(ret, shop=_return_shop_blocks(db, [ret])[ret.id])

def preview_return(db: Session, current_user: User, sale_id: int, payload: SaleReturnCreate) -> dict:
    """What a return would hand back, before it is recorded: the same plan and the same split create_return stores,
    with nothing written.

    The counter needs the split while the customer is still at the window, not after the money left the drawer: on an
    insured invoice the company's share of the returned line is not the customer's money, and debt the customer has
    already paid comes back as cash instead of cancelling debt. Running the real calculation inside a savepoint and
    rolling it back is what keeps the screen from drifting from the figures the return records."""
    sale = db.query(Sale).options(joinedload(Sale.items)).filter(Sale.id == sale_id).first()
    if not sale:
        raise ApiError(404, "sale_not_found", "Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        raise ApiError(404, "sale_not_found", "Sale not found.")  # another branch's invoice is not visible to staff
    if sale.status != "completed":
        raise ApiError(400, "sale_not_completed", "Only completed sales can have returns.")
    refuse_while_with_driver(sale.order_type, sale.delivery_status)
    refuse_unremitted_delivery_cash(db, sale)
    wanted = _wanted_lines(payload)

    savepoint = db.begin_nested()
    try:
        plan = _plan_sale_refund(db, sale, wanted)
        refund_total = sum((a for *_, a in plan), Decimal("0"))
        refunded_before = sum((D(r.refund_amount) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == sale.id).all()), Decimal("0"))
        company_part = insurance_service.reverse_for_return(sale, refund_total, refunded_before)  # undone by the rollback
        rails = _return_rails(db, sale, refund_total, company_part, refunded_before)
        debt_part = _return_debt_part(db, sale, refund_total)
    finally:
        savepoint.rollback()  # a preview reads the claim's reversal and the return plan; it must not keep either

    net = max(Decimal("0"), refund_total - company_part - debt_part)
    method = max(rails, key=lambda m: rails[m]) if rails else (sale.payment_method or "cash")
    return {
        "sale_id": sale.id,
        "refund_amount": money_float(refund_total),
        "company_part": money_float(company_part),
        "debt_part": money_float(debt_part),
        "net_to_customer": money_float(net),
        "refund_method": method,
        "rails": {m: money_float(v) for m, v in rails.items()} if rails else None,
    }


REFUND_METHODS = ("cash", "card", "instapay", "wallet")


def _quantity_in_tablets(quantity: int, unit: str, med: Medicine) -> int:
    normalized = (unit or "box").lower()
    if normalized == "box":
        return int(quantity) * tablets_per_box(med)
    if normalized == "strip":
        return int(quantity) * max(1, med.tablets_per_strip or 1)
    return int(quantity)


def _no_invoice_return_allowance(db: Session, branch_id: int, med: Medicine) -> tuple[int, Decimal]:
    """The tablets still returnable and the money still refundable, read off the same queue the price comes from.

    Price and cap have to be one computation. When they were two, the cap counted a sale the price queue had already
    dropped and refused a box it could price: two boxes in the branch, the 114.00 one returned on its invoice, and the
    102.60 box behind it came back as 409 "exceeds the 102.60 still returnable" against a refund of 114.00
    (#2089 follow-up). One queue, one answer.
    """
    lines = _fifo_open_lines(db, branch_id, med)
    quantity = sum(line["left"] for line in lines)
    value = sum((line["per_tablet"] * D(line["left"]) for line in lines), Decimal("0"))
    return quantity, money_round(value)


def _allowance_words(med, tablets: int) -> tuple[str, str]:
    """A quantity of tablets in the till's own words: the unit this medicine is actually sold in, Arabic and English.

    A medicine sold by the box only must never be counted in tablets on the screen (one tablet is one box for those,
    and one tablet is one strip for a medicine sold by the strip), so the figure stays exact in every case.
    """
    if int(med.tablets_per_strip or 1) > 1:
        return f"{tablets} قرص", f"{tablets} tablets"
    if int(med.strips_per_box or 1) > 1:
        return f"{tablets} شريط", f"{tablets} strips"
    return f"{tablets} علبة", f"{tablets} boxes"


def _batch_from_the_sale_line(db: Session, branch_id: int, med: Medicine, linked_sale_id: Optional[int]):
    """The lot the sold unit came off, for a return that names no lot of its own (#2054).

    The line carries the lot number even when `batch_id` is empty (older lines and the ones the till picked by FEFO
    never filled it), so the lot is found by number inside the branch. With an invoice, that invoice answers. Without
    one, the app's own rule answers: the goods a customer brings back are the ones they bought last, so the newest
    open sale line of this medicine names the lot. None means no line recorded a lot, and the caller keeps the old
    fallback.
    """
    number = ""
    if linked_sale_id is not None:
        row = (db.query(SaleItem)
               .filter(SaleItem.sale_id == linked_sale_id, SaleItem.medicine_id == med.id,
                       SaleItem.batch_number.isnot(None), SaleItem.batch_number != "")
               .order_by(SaleItem.id.desc()).first())
        number = (row.batch_number or "").strip() if row is not None else ""
    else:
        for _sale, item, _left in _open_sale_lines(db, branch_id, med.id, None):
            number = (item.batch_number or "").strip()
            if number:
                break
    if not number:
        return None
    return (db.query(MedicineBatch)
            .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id,
                    MedicineBatch.batch_number == number)
            .order_by(MedicineBatch.expiry_date.desc())
            .with_for_update().populate_existing().first())


def _open_sale_lines(db: Session, branch_id: int, medicine_id: int, sale_id: Optional[int] = None) -> list:
    """Every sale line of this medicine in this branch, newest first, with the tablets still returnable on it.

    A return entered without the invoice reads the split from one of these: how much of that line the insurer carried
    and how much the customer paid. The newest line is tried first - the goods a customer brings back are the ones they
    bought last - and a line that is already fully returned is not a source at all."""
    q = (
        db.query(SaleItem, Sale)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.branch_id == branch_id, Sale.status == "completed", SaleItem.medicine_id == medicine_id)
    )
    if sale_id is not None:
        # the invoice the cashier is on, and no other: the newest open line of the same medicine can belong to a
        # different invoice, and a return that came off this one must never be booked against that one (#2123)
        q = q.filter(Sale.id == sale_id)
    rows = q.order_by(Sale.created_at.desc(), SaleItem.id.desc()).all()
    out = []
    for item, sale in rows:
        size = 1 if item.medicine is None else _unit_tablets(item.medicine, item.unit or "box", item)
        line_tabs = int(item.quantity) * size
        done_qty, _done_amount = returned_so_far(db, item.id)
        done_tabs = int((D(done_qty) * D(size)).to_integral_value(rounding=ROUND_HALF_UP))
        left = line_tabs - done_tabs
        if left > 0:
            out.append((sale, item, left))
    return out


def _fifo_open_lines(db: Session, branch_id: int, med: Medicine) -> list:
    """The medicine's open sale lines, oldest first, each with the gross one tablet of it took from the customer.

    `_open_sale_lines` answers newest first because the insurance split has to come off the invoice the customer is
    holding. The money is the other way round: a return without an invoice names no sale, so the only order that
    neither leaks cash nor strands a box is the order the boxes left the shelf (#2089, #2223). What already came back
    is taken off the oldest lines first for the same reason - a standalone return records no line of its own, so the
    quantity it took can only be read as the front of the queue.
    """
    rows = (
        db.query(SaleItem, Sale)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.branch_id == branch_id, Sale.status == "completed", SaleItem.medicine_id == med.id)
        .order_by(Sale.created_at.asc(), SaleItem.id.asc())
        .all()
    )
    if not rows:
        return []
    # What the line took from the customer, spread the one way the bill is spread everywhere (#1939). Since #2074 the
    # allowance caps a no-invoice refund at the line's gross, and a mixed bill gives each line its own share of the
    # tax: measured on 100.00 taxable + 100.00 exempt at 14% with a 20.00 invoice discount, the taxable line's gross
    # is 114.00 while its share of the invoice total is 102.60, and capping at the gross refused a full return of that
    # line.
    paid_by_sale: dict = {}
    lines = []
    for item, sale in rows:
        if sale.id not in paid_by_sale:
            paid_by_sale[sale.id] = paid_by_line(sale)
        size = _unit_tablets(med, item.unit or "box", item)
        tablets = int(item.quantity) * size
        if tablets <= 0:
            continue
        gross = paid_by_sale[sale.id].get(item.id, Decimal("0"))
        lines.append({"sale_item_id": item.id, "tablets": tablets, "per_tablet": gross / tablets})
    # A return that names a line which has already left the queue (its sale was refunded or voided) is not counted
    # again: that money went back with the line it belonged to, and counting it would strand the line that is still
    # open - a 114.00 box returned on its invoice made the 102.60 box behind it unreturnable (#2089 follow-up).
    line_ids = {line["sale_item_id"] for line in lines}
    returned = 0
    for sale_item_id, quantity, unit in (
        db.query(SaleReturnItem.sale_item_id, SaleReturnItem.quantity, SaleReturnItem.unit)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .filter(SaleReturn.branch_id == branch_id, SaleReturnItem.medicine_id == med.id)
        .all()
    ):
        if sale_item_id is not None and sale_item_id not in line_ids:
            continue
        returned += _quantity_in_tablets(quantity, unit or "box", med)
    out = []
    for line in lines:
        left = line["tablets"]
        if returned > 0:
            take = min(returned, left)
            left -= take
            returned -= take
        if left > 0:
            out.append({"left": left, "per_tablet": line["per_tablet"]})
    return out


def _no_invoice_amount(db: Session, branch_id: int, med: Medicine, tablets: int, already_taken: int) -> Optional[Decimal]:
    """What the customer paid for the next `tablets` of this medicine, off the oldest open sale lines.

    `already_taken` is what earlier lines of the same request have claimed, so one return cannot draw the same
    money twice. None means there is nothing sold to price from, or the request asks for more tablets than the
    branch has sold - the allowance check says that in its own sentence, with the quantity in the till's words.
    """
    lines = _fifo_open_lines(db, branch_id, med)
    if not lines:
        return None
    skip, amount, left_to_price = already_taken, Decimal("0"), tablets
    for line in lines:
        if skip >= line["left"]:
            skip -= line["left"]
            continue
        take = min(left_to_price, line["left"] - skip)
        amount += line["per_tablet"] * take
        left_to_price -= take
        skip = 0
        if left_to_price <= 0:
            break
    if left_to_price > 0:
        return None
    return money_round(amount)


def _newest_line_for(lines: list, tablets: int, batch_id: Optional[int] = None):
    """The still-returnable sale line that can carry this many tablets, taken out of `lines` so one request cannot
    draw the same line twice.

    The batch the customer handed back decides when the till named one: the same medicine can be sold twice, once on a
    claim and once for cash, and reading the wrong line would take money off the wrong customer's insurer. Only when no
    line was sold from that batch does the newest open line answer."""
    if batch_id is not None:
        for i, (sale, item, left) in enumerate(lines):
            if getattr(item, "batch_id", None) == batch_id and left >= tablets:
                lines.pop(i)
                return sale, item, left
    for i, (sale, item, left) in enumerate(lines):
        if left >= tablets:
            lines.pop(i)
            return sale, item, left
    return None


def _returned_off_this_sale_without_it(db: Session, sale: Sale) -> Decimal:
    """What already came back off this sale's lines through a return that has no `sale_id` (the invoice-less route).

    Those rows carry the sale item they came off, so the line knows how much of itself is gone; the sale does not,
    because the return never named it."""
    item_ids = [it.id for it in sale.items]
    if not item_ids:
        return Decimal("0")
    total = (
        db.query(func.coalesce(func.sum(SaleReturnItem.amount), 0))
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .filter(SaleReturnItem.sale_item_id.in_(item_ids), SaleReturn.sale_id.is_(None))
        .scalar()
    )
    return D(total or 0)


def _sold_insured_here(db: Session, branch_id: int, medicine_id: int) -> bool:
    """Was this medicine ever sold on an insurance claim in this branch? If it was, a return that cannot name the
    invoice cannot know the customer's share, and the price of the pack is not a substitute for that share."""
    return (
        db.query(SaleItem.id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(SaleClaim, SaleClaim.sale_id == Sale.id)
        .filter(Sale.branch_id == branch_id, Sale.status.in_(("completed", "refunded")),
                SaleItem.medicine_id == medicine_id)
        .first()
        is not None
    )


def create_return_invoice(db: Session, current_user: User, payload: ReturnInvoiceCreate, idem_key: Optional[str] = None,
                          approved_by: Optional[User] = None) -> dict:
    """Return invoice that is not tied to an old sale: the customer brings back any items.
    Stock goes back into a batch, the money goes back by the chosen method.

    Above the owner's approval limit a non-owner's return is not executed: it is recorded as a pending
    `ReturnApprovalRequest` for the owner. `approved_by` is set only by the approval path, which runs the very
    return the pharmacist asked for and names the owner in the audit."""
    method = (payload.refund_method or "cash").lower()
    if method not in REFUND_METHODS:
        raise ApiError(400, "refund_method_invalid", "Refund method must be cash, card, instapay or wallet.")
    branch_id = payload.branch_id or current_user.branch_id
    if not branch_id:
        raise ApiError(400, "branch_required", "Choose a branch.")
    if not is_owner(current_user) and current_user.branch_id and branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "This is not your branch.")
    can_set_price = has_role(current_user, "admin", "pharmacist")

    linked_sale_id = None
    if payload.sale_id is not None:
        linked = db.query(Sale).filter(Sale.id == payload.sale_id, Sale.branch_id == branch_id).first()
        if linked is None:
            raise ApiError(404, "sale_not_found",
                           f"Invoice #{payload.sale_id} is not in this branch. (الفاتورة رقم {payload.sale_id} "
                           f"مش في الفرع ده.)")
        linked_sale_id = linked.id

    key = clean_idempotency_key(idem_key, payload.idempotency_key)
    with WRITE_LOCK:
        # Compare with the invoice this request names, not with None: the return written under the key carries the
        # sale_id, so passing None made every retry of an invoice-linked return answer 422 "used for a different
        # return" - the cashier saw an error on a return that had already gone through (#1969 follow-up).
        replay = _replay(db, key, linked_sale_id, _requested_lines(payload))
        if replay is not None:
            if replay["branch_id"] != branch_id:
                raise ApiError(422, "idempotency_key_reused", "This idempotency key was used for a different return.")
            return replay
        refund_shift = _refund_drawer(db, branch_id, approved_by, current_user)
        # who is bringing the goods back (optional): a named customer's unpaid balance is settled before any cash
        # leaves the drawer, so the customer row is taken here, after the drawer and before the medicines (#1711)
        customer = _named_customer(db, payload.customer_id)
        # Serialize return allowance checks per medicine across workers, not only threads
        # inside one process. The lock is held until the transaction commits or rolls back.
        medicine_ids = sorted({line.medicine_id for line in payload.items})
        locked_medicines = (
            db.query(Medicine)
            .filter(Medicine.id.in_(medicine_ids))
            .order_by(Medicine.id)
            .with_for_update()
            .all()
        )
        medicines_by_id = {med.id: med for med in locked_medicines}
        from app.shared.services import get_settings_dict  # local import: shared services imports pos

        settings = get_settings_dict(db)
        plan = []
        quarantine: dict = {}  # id(line) -> recall holding that line's new batch in quarantine
        source_lines: dict[int, list] = {}  # medicine id -> its still-returnable sale lines, newest first
        fifo_taken: dict[int, int] = {}  # medicine id -> tablets this request has already priced off the oldest lines
        sourced: list = []  # (sale, amount) for every line that came off a real sale
        for line in payload.items:
            med = medicines_by_id.get(line.medicine_id)
            if not med:
                raise ApiError(404, "medicine_not_found", f"Medicine #{line.medicine_id} not found.")
            unit = (line.unit or "box").lower()
            if unit not in ("box", "strip", "tablet"):
                raise ApiError(400, "quantity_invalid", "Unit must be box, strip or tablet.")
            tpb = tablets_per_box(med)
            strips = max(1, med.strips_per_box or 1)
            if unit == "strip" and strips <= 1:
                # a box of one strip IS the box: reading a strip as a fraction of it would refund part of the pack
                # and put part of a box back on the shelf, so it is refused like any unit the medicine is not sold in
                raise ApiError(400, "return_unit_invalid",
                               f"{med.name_en}: This medicine is not sold by strip.")
            # a unit the medicine is not sold in is a refusal before any money or stock moves, not a ValueError out
            # of unit_size in the middle of writing the return (#2368)
            require_unit_size(med, unit)
            # The catalogue's selling price is a net; the price the customer pays - and the only figure the
            # pharmacist sees, types and hands back - is that net with the VAT inside it. One price, one meaning,
            # whatever route the return came in on (#2074).
            rate = _medicine_tax_rate(settings, med)
            if unit == "strip":
                shelf_net = D(med.selling_price) / D(strips)
            elif unit == "tablet":
                shelf_net = D(med.selling_price) / D(tpb)
            else:
                shelf_net = D(med.selling_price)
            # unrounded: rounding a tablet's share first loses the fraction of a piaster on a whole box
            # (30 tablets at 0.8333 came to 24.90 for a 25.00 box), so only the amount is rounded
            default_price = shelf_net * (Decimal("1") + rate)
            # A return with no invoice behind it is priced from the sale lines it consumes, oldest first, not from
            # the shelf today: the catalogue price is bigger than a discounted sale (the box could not come back at
            # all) and bigger than a sale made before a price rise (the drawer paid out money that never came in).
            # The line's own gross is what the customer paid, discount and VAT inside it (#2089, #2223).
            fifo_amount = None
            if linked_sale_id is None:
                requested_tablets = _quantity_in_tablets(line.quantity, unit, med)
                fifo_amount = _no_invoice_amount(db, branch_id, med, requested_tablets, fifo_taken.get(med.id, 0))
                fifo_taken[med.id] = fifo_taken.get(med.id, 0) + requested_tablets
                if fifo_amount is not None and D(line.quantity) > 0:
                    default_price = fifo_amount / D(line.quantity)
            price = default_price if line.unit_price is None else D(line.unit_price)
            if abs(price - default_price) > Decimal("0.01") and not can_set_price:
                raise ApiError(403, "refund_price_forbidden", "You cannot change the refund price. Ask the pharmacist or the owner.")

            batch = None
            if line.batch_id:
                # locked + repopulated: the write below restores absolute quantity/loose_units from this read
                batch = db.query(MedicineBatch).filter(MedicineBatch.id == line.batch_id).with_for_update().populate_existing().first()
                if not batch or batch.medicine_id != med.id or batch.branch_id != branch_id:
                    raise ApiError(400, "batch_mismatch", f"That batch does not belong to {med.name_en} in this branch.")
                if batch.status in ("disposed", "returned"):
                    # a batch written off or sent back to the supplier stays closed; reactivating it would put destroyed stock on the shelf
                    raise ApiError(400, "batch_unavailable", f"Batch {batch.batch_number} of {med.name_en} was disposed or returned to the supplier. Choose another batch.")
            elif (line.batch_number or "").strip() and line.expiry_date:  # a blank number is no number
                if line.expiry_date <= clock.today():
                    raise ApiError(400, "batch_expired", f"{med.name_en} is expired, it cannot go back to stock.")
                lot_recall = _quarantining_recall(db, med.id, line.batch_number)
                # the lot is looked up whatever its status: the unique index on (medicine, branch, number, expiry)
                # does not care about status, so building a second row for a lot that is already on the shelf is
                # an IntegrityError, and the savepoint recovery then crashed on a detached instance (#2368)
                batch = (
                    db.query(MedicineBatch)
                    .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id,
                            MedicineBatch.batch_number == line.batch_number.strip(),
                            MedicineBatch.expiry_date == line.expiry_date)
                    .with_for_update().populate_existing().first()
                )
                if batch is not None and batch.status in ("disposed", "returned"):
                    # the same refusal the batch_id branch gives: a written-off lot stays closed
                    raise ApiError(400, "batch_unavailable",
                                   f"Batch {batch.batch_number} of {med.name_en} was disposed or returned to the "
                                   f"supplier. Choose another batch.")
                if batch is not None and lot_recall is not None:
                    # a recalled lot comes back quarantined, never as sellable stock
                    quarantine[id(line)] = lot_recall
                if batch is None and not getattr(line, "create_missing_batch", False):
                    # the same refusal the batch_id branch gives: a lot that is not on the shelf is not opened by
                    # naming it, or a typo becomes inventory that sells at full price with a normal-looking entry
                    raise ApiError(400, "batch_mismatch",
                                   f"Batch {line.batch_number.strip()} of {med.name_en} is not in this branch. "
                                   f"Confirm that you mean to open a new batch.")
                if batch is None:
                    batch = MedicineBatch(
                        medicine_id=med.id, branch_id=branch_id, batch_number=line.batch_number.strip(),
                        expiry_date=line.expiry_date, quantity=0, loose_units=0, initial_quantity=0,
                        purchase_price=med.purchase_price or 0.0,
                        # a lot opened here has no receipt behind it and nobody set a batch price for it, so it opens
                        # at the medicine's own shelf price: under pricing_policy = batch_price a NULL price would
                        # sell it at the medicine price anyway, but silently and with nothing on the batch to read
                        selling_price=med.selling_price,
                        status="recalled" if lot_recall is not None else "active",
                    )
            else:
                # The invoice knows which lot went out: its line carries the lot number even when it carries no id.
                # A return that names no lot used to take the lot with the latest expiry, which is how a box off an
                # expired lot came back onto a healthy one and sold as new (#2054).
                batch = _batch_from_the_sale_line(db, branch_id, med, linked_sale_id)
                if batch is None:
                    batch = (
                        db.query(MedicineBatch)
                        .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id, MedicineBatch.status == "active")
                        .order_by(MedicineBatch.expiry_date.desc())
                        .with_for_update()
                        .populate_existing()  # the write below restores absolute quantity/loose_units from this read
                        .first()
                    )
                if not batch:
                    raise ApiError(400, "return_batch_required", f"{med.name_en} has no batch here. Give a batch number and expiry date.")
            # An expired lot is a lot the customer can bring a box back from, and refusing it was the defect: the
            # pharmacist who names it gets a 400, drops the lot number, and the unit lands on a healthy lot where it
            # sells as new (#2054). The truth is accepted and written where it belongs; the lot's own expiry keeps it
            # off the shelf, because the till refuses to sell from an expired lot.
            # The refund the till computed stays as it is; what the sale line adds is the split - the customer paid
            # their share of that line and the insurer paid the rest, and only the line knows the two apart (#1979).
            tablets = _quantity_in_tablets(line.quantity, unit, med)
            # A price the pharmacist typed is a deliberate figure (a damaged box comes back for less), so it stands and
            # the allowance still caps it. With no price given, the sale line decides - never the pack's price (#1979).
            # One path for both routes: the sale line is resolved first, whatever the price says. `unit_price` is a
            # value on that line - a damaged box comes back for less - never a switch that decides which checks run.
            # A typed price used to skip the link and, with it, the question of whether this invoice sold the item
            # at all, so a return could be booked against an invoice that never sold it (#2123).
            invoice_lines = source_lines.setdefault(med.id, _open_sale_lines(db, branch_id, med.id, linked_sale_id))
            source = _newest_line_for(invoice_lines, tablets, getattr(batch, "id", None))
            amount = None
            src_item_id = None
            net_unit = None
            if linked_sale_id is not None and source is None:
                # two questions, two answers: the invoice never sold this medicine (400), or it sold it and what is
                # left on it cannot cover this return (409). One code for both told the cashier the wrong story.
                sold_here = db.query(SaleItem.id).filter(
                    SaleItem.sale_id == linked_sale_id, SaleItem.medicine_id == med.id).first()
                if sold_here is None:
                    raise ApiError(
                        400,
                        "return_item_not_on_invoice",
                        f"{med.name_en}: الصنف ده مش على الفاتورة رقم {linked_sale_id}. "
                        f"({med.name_en}: this item is not on invoice #{linked_sale_id}; return it from the invoice "
                        f"it was sold on, or without an invoice.)",
                    )
                raise ApiError(
                    409,
                    "return_quantity_exceeds_sales",
                    f"{med.name_en}: الكمية المطلوبة أكبر من اللي لسه ممكن يرجع من الفاتورة رقم {linked_sale_id}. "
                    f"({med.name_en}: invoice #{linked_sale_id} has less of this left to return than was asked.)",
                )
            if linked_sale_id is not None and line.unit_price is not None:
                # The invoice names the line that was sold, so the line is the only price this return may read. A
                # figure in the request would pay the customer something other than what they paid on a posted
                # document, and it used to win silently (#2387).
                raise ApiError(
                    400,
                    "refund_price_not_allowed",
                    f"{med.name_en}: المرتجع مربوط بالفاتورة رقم {linked_sale_id}، وسعره بييجي من سطر البيع نفسه. "
                    f"مينفعش يتبعت سعر في الطلب. (Invoice #{linked_sale_id} prices this return: the price comes "
                    f"from the sale line, so a price in the request is refused.)",
                )
            if line.unit_price is not None:
                # A price the pharmacist typed is the money the customer leaves with, VAT inside it - never a net
                # with the tax added on top, which would pay more than the pharmacist said (#2074 follow-up). The
                # net per unit is stored beside the amount, so every reader takes the same tax back out of the same
                # figure without needing to know the rate.
                rate = _medicine_tax_rate(settings, med)
                amount = money_round(price * D(line.quantity))
                net_unit = ((D(amount) / (Decimal("1") + rate)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                            / D(line.quantity)) if line.quantity else D(amount)
            if source is not None:
                src_sale, src_item, _left = source
                # the line this came off is recorded on the item: without it the same sale line reads as still
                # returnable on the next return, and the customer is paid twice for one box (#1979)
                src_item_id = src_item.id
                if linked_sale_id is not None:
                    # The invoice named the line, so the line is the source: what the customer paid for this many
                    # tablets comes back, whatever the shelf says today and whatever the request said. This is the
                    # same figure `_plan_sale_refund` refunds on the invoice's own route, so the two routes for one
                    # return cannot answer two different numbers (#2387).
                    amount = _paid_share_for_quantity(src_sale, src_item, tablets)
                elif line.unit_price is None:
                    # No invoice behind it: the shelf price stands, VAT already inside it, unless the sale lines it
                    # consumes price it first (#2089). What it must not do is go up by the sale line's VAT a second
                    # time - 114.00 x 114/100 paid 129.96 for a 114.00 box (#2074 follow-up).
                    amount = (fifo_amount if fifo_amount is not None
                              else money_round(price * D(line.quantity)))
                # the money side of the line, and the share of it the insurer carried (#1979): the refund as the
                # customer gets it, the same figure the claim is reversed against on the invoice-linked route
                sourced.append((src_sale, D(amount) if amount is not None else money_round(price * D(line.quantity))))
            elif _sold_insured_here(db, branch_id, med.id):
                # guessing here pays the customer the insurer's share and leaves the claim standing (#1979)
                raise ApiError(
                    409,
                    "return_insured_needs_invoice",
                    f"{med.name_en}: الصنف ده اتباع بتأمين، ومحتاجين الفاتورة عشان نعرف حصة العميل. "
                    f"({med.name_en}: this item was sold on an insurance claim; the invoice is needed to know the "
                    f"customer's share. Bring the invoice, or return it from the invoice in the sales history.)",
                )
            plan.append((med, batch, unit, line.quantity, price, tpb, quarantine.get(id(line)), amount, src_item_id,
                         net_unit))

        # Pool duplicate request lines by medicine so splitting a large return across
        # multiple lines cannot bypass either the quantity or value allowance.
        requested_by_medicine: dict[int, dict] = {}
        for med, _batch, unit, quantity, price, tpb, _rc, _amount, _src, _net in plan:
            request = requested_by_medicine.setdefault(
                med.id,
                {"medicine": med, "quantity": 0, "amount": Decimal("0")},
            )
            request["quantity"] += _quantity_in_tablets(quantity, unit, med)
            request["amount"] += money_round(price * D(quantity)) if _amount is None else D(_amount)

        for request in requested_by_medicine.values():
            med = request["medicine"]
            available_quantity, available_value = _no_invoice_return_allowance(db, branch_id, med)
            if request["quantity"] > available_quantity:
                # the cashier has to know what the allowance actually is, in tablets like the rest of the till,
                # or the only way forward is to guess a smaller number and try again
                ar_asked, en_asked = _allowance_words(med, request["quantity"])
                ar_left, en_left = _allowance_words(med, available_quantity)
                raise ApiError(
                    409,
                    "return_quantity_exceeds_sales",
                    f"{med.name_en}: مينفعش ترجّع {ar_asked}. اللي اتباع في الفرع ده ولسه ما رجعش {ar_left}. "
                    f"({med.name_en}: cannot return {en_asked}; only {en_left} are still returnable, "
                    f"the rest was already returned or never sold in this branch.)",
                )
            if money_round(request["amount"]) > available_value:
                raise ApiError(
                    409,
                    "return_amount_exceeds_sales",
                    f"{med.name_en}: المرتجع بقيمة {money_float(money_round(request['amount'])):.2f} جنيه، واللي لسه ممكن يترجع قيمته "
                    f"{money_float(available_value):.2f} جنيه. "
                    f"({med.name_en}: a refund of {money_float(money_round(request['amount'])):.2f} EGP exceeds the "
                    f"{money_float(available_value):.2f} EGP still returnable in this branch.)",
                )

        total = sum((money_round(p * D(q)) if amount is None else D(amount)
                     for _m, _b, _u, q, p, _t, _rc, amount, _src, _net in plan), Decimal("0"))
        # The insurer's share of this refund, taken off its claim exactly as the invoice-linked route takes it. One
        # call per return, in the order the lines came in, so a sale returned in pieces reverses the same total.
        company_total = Decimal("0")
        prior_refunded: dict[int, Decimal] = {}
        for src_sale, amount in sourced:
            if src_sale.id not in prior_refunded:
                prior_refunded[src_sale.id] = sum(
                    (D(r.refund_amount) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == src_sale.id).all()),
                    Decimal("0")) + _returned_off_this_sale_without_it(db, src_sale)
            company_total += insurance_service.reverse_for_return(src_sale, D(amount), prior_refunded[src_sale.id])
            prior_refunded[src_sale.id] += D(amount)
        conditions = _conditions(payload, lambda line: line.medicine_id)
        # the balance this return settles, and the rest: only the rest is money the drawer has to find
        debt_settled = _settle_against_balance(customer, total)
        cash_out = money_round(total - debt_settled)
        # Above the owner's limit a non-owner's return waits for the owner: the till gets a pending request back
        # instead of a refusal, and nothing moves until the owner approves it. The approval path passes approved_by.
        # The limit is on the return's whole value, with the cash as a second check: the part that settles a balance
        # never leaves the drawer, but it is money the shop gives up all the same (#2041).
        approval_threshold = _limit_for_owner(db, current_user, approved_by, total, cash_out)
        if approval_threshold is not None:
            request = ReturnApprovalRequest(
                branch_id=branch_id, shift_id=refund_shift.id if refund_shift is not None else None,
                sale_id=linked_sale_id,
                customer_id=customer.id if customer is not None else None,
                refund_method=method, reason=(payload.reason or "")[:255],
                lines=json.dumps([line.model_dump(mode="json") for line in payload.items]),
                total=money_for_column(ReturnApprovalRequest.total, cash_out),
                refund_value=money_for_column(ReturnApprovalRequest.refund_value, total),
                debt_cancelled=money_for_column(ReturnApprovalRequest.debt_cancelled, debt_settled),
                requested_by=current_user.id, status="pending", created_at=clock.now(),
            )
            db.add(request)
            db.flush()
            log_audit(db, "RETURN_APPROVAL_REQUESTED", "return_approval_request", str(request.id),
                      f"Return invoice {money_float(total):.2f} EGP by {method} is above {approval_threshold:.2f} "
                      f"({money_float(cash_out):.2f} out of the drawer); waiting for the owner." +
                      (f" {money_float(debt_settled):.2f} of it settles customer #{customer.id}'s balance."
                       if debt_settled > 0 else ""), user=current_user, severity="warning")
            db.commit()
            return {"pending": True, "request_id": request.id, "total": money_float(cash_out),
                    "threshold": money_float(approval_threshold), "refund_amount": money_float(total),
                    "debt_settled": money_float(debt_settled),
                    "customer_id": customer.id if customer is not None else None}
        # a return that names its invoice is booked against it; one that names none keeps an empty header and lets
        # its lines carry the sale they came off - the customer's receipt must not print an invoice number for a
        # return that was made without one (#2123)
        ret = SaleReturn(
            sale_id=linked_sale_id, branch_id=branch_id, shift_id=refund_shift.id,
            customer_id=customer.id if customer is not None else None,
            user_id=current_user.id, refund_method=method,
            refund_amount=money_for_column(SaleReturn.refund_amount, total), company_part=money_for_column(SaleReturn.company_part, company_total),
            # a named customer's split is stored on the return, so later payments cannot move the drawer figures
            debt_part=(money_float(debt_settled) if customer is not None else None),
            reason=(payload.reason or "")[:255], idempotency_key=key,
        )
        db.add(ret)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            replay = _replay(db, key, linked_sale_id, _requested_lines(payload))
            if replay is None:
                raise
            return replay
        _freeze_return_identity(db, ret)
        # what the customer paid for each invoice line this return names, read once: the return line stores its own
        # share so its VAT never moves when the split rule does (#1939 follow-up)
        src_shares = {}
        src_ids = {entry[8] for entry in plan if entry[8]}
        if src_ids:
            for src in db.query(SaleItem).filter(SaleItem.id.in_(src_ids)).all():
                src_sale = getattr(src, "sale", None)
                if src_sale is not None:
                    src_shares[src.id] = money_float(_paid_share_of_line(src_sale, src))
        for med, batch, unit, qty, price, tpb, lot_recall, amount, src_item_id, net_unit in plan:
            condition = conditions.get(med.id, "sellable")
            if condition != "sellable":
                # a damaged or expired unit never lands on a shelf row: no lot is opened for it and nothing is restored
                lot_recall = None
            if batch.id is None and condition == "sellable":
                db.add(batch)
                try:
                    with db.begin_nested():  # savepoint: losing this race must not sink the whole return
                        db.flush()
                except IntegrityError:
                    # a concurrent return opened the same lot first (the unique active-lot index fired) and
                    # committed: restore into that row, locked and fresh, instead of failing the return
                    number, expiry = batch.batch_number, batch.expiry_date
                    try:
                        db.expunge(batch)  # the pending insert stays queued otherwise and re-fails at commit
                    except Exception:  # already detached by the savepoint rollback: nothing to expunge
                        pass
                    batch = (
                        db.query(MedicineBatch)
                        .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id,
                                MedicineBatch.batch_number == number, MedicineBatch.expiry_date == expiry,
                                MedicineBatch.status == batch.status)
                        .with_for_update().populate_existing().one()
                    )
            if lot_recall is not None:
                item = db.query(BatchRecallItem).filter(BatchRecallItem.recall_id == lot_recall.id, BatchRecallItem.batch_id == batch.id).first()
                if item is None:
                    db.add(BatchRecallItem(recall_id=lot_recall.id, batch_id=batch.id, branch_id=branch_id, quantity=qty))
                else:
                    db.execute(update(BatchRecallItem).where(BatchRecallItem.id == item.id).values(quantity=BatchRecallItem.quantity + qty))
            if condition == "sellable":
                if unit == "strip":
                    # a strip is never a whole box on the shelf: it goes back as loose tablets, like a tablet return
                    restore_tablets(batch, qty * max(1, med.tablets_per_strip or 1), tpb, db=db)
                elif unit == "tablet":
                    restore_tablets(batch, qty, tpb, db=db)
                else:
                    # a SQL increment, not an absolute write: a tablet line on the same batch may already have
                    # restored through its own statement, and an ORM write of a stale read would undo it
                    if getattr(batch, "id", None) is None:
                        batch.quantity = (batch.quantity or 0) + qty
                    else:
                        db.execute(update(MedicineBatch).where(MedicineBatch.id == batch.id)
                                   .values(quantity=MedicineBatch.quantity + qty))
                        db.expire(batch, ["quantity", "loose_units"])
                if batch.status not in ("active", "recalled"):  # a recalled lot stays quarantined, the returned units go back into it
                    batch.status = "active"
            line_amount = money_round(price * qty) if amount is None else money_round(D(amount))
            # the price of the unit that came back, not the pack's: what the voucher prints next to the quantity
            per_unit = net_unit if net_unit is not None else (
                (D(line_amount) / D(qty)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if qty else D(line_amount))
            db.add(SaleReturnItem(return_id=ret.id, sale_item_id=src_item_id, medicine_id=med.id,
                                  batch_id=(batch.id if batch.id is not None else None), unit=unit,
                                  unit_price=money_for_column(SaleReturnItem.unit_price, per_unit), quantity=qty, amount=money_float(line_amount),
                                  paid_share=src_shares.get(src_item_id), condition=condition))
            if condition == "sellable":
                db.add(
                    StockMovement(
                        medicine_id=med.id, batch_id=batch.id, branch_id=branch_id, movement_type="refund",
                        quantity_change=qty * require_unit_size(med, unit), units_per_box=tablets_per_box(med),
                        **movement_cost(med.purchase_price or 0.0, med), reference_type="RETURN",
                        reference_id=ret.id, reason=f"Return invoice RET-{ret.id:05d}", user_id=current_user.id,
                    )
                )
        # The VAT this return hands back, stored on the return itself: a return entered without the invoice has no
        # sale to read a line tax from afterwards, so the ledger and both VAT reports read this row instead of
        # recomputing a figure nobody can reconstruct (#2074). One place computes it, everything else reads it.
        db.flush()
        ret.tax_amount = money_float(refund_tax_of(ret, None))
        if customer is not None and debt_settled > 0:
            # the balance goes down by what the return settled: the same document the statement reads
            customer.debt_balance = money_float(max(Decimal("0"), D(customer.debt_balance) - debt_settled))
        log_audit(
            db, "SALE_RETURN", "return", str(ret.id),
            f"Return invoice RET-{ret.id:05d}: {money_float(total):.2f} EGP back by {method}"
            + (f"; {money_float(debt_settled):.2f} settled against customer #{customer.id}'s balance"
               f" ({money_float(cash_out):.2f} out of the drawer)" if customer is not None else ""),
            user=current_user, severity="warning",
        )
        if approved_by is not None:
            log_audit(db, "RETURN_APPROVED_BY_OWNER", "return", str(ret.id),
                      f"Owner {approved_by.username} approved return RET-{ret.id:05d} for "
                      f"{current_user.username}: {money_float(total):.2f} EGP above the limit.",
                      user=approved_by, severity="warning")
        db.commit()
        db.refresh(ret)
        # the return's e-receipt UUID is decided here, so the voucher prints the one ETA will receive (#1837)
        from app.modules.finance.einvoice_queue import enqueue_return_receipt_quietly
        enqueue_return_receipt_quietly(db, ret)
        return _serialize_return(ret, shop=_return_shop_blocks(db, [ret])[ret.id])


def download_return_receipt_pdf(return_id: int, db: Session, current_user: User):
    ret = (db.query(SaleReturn).options(joinedload(SaleReturn.sale), joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
           .filter(SaleReturn.id == return_id).first())
    if not ret:
        raise ApiError(404, "return_not_found", "Return not found.")
    if not in_own_branch(current_user, ret.branch_id):
        raise ApiError(404, "return_not_found", "Return not found.")  # another branch's receipt is not visible to staff
    from fastapi import Response
    from app.modules.finance.einvoice_service import return_receipt_eta
    from app.shared.services import build_return_receipt_pdf, get_settings_dict
    settings = get_settings_dict(db)
    # The voucher prints the identity frozen when the return was booked, not today's settings (#2109): a March return
    # reprinted in July prints March's tax number, the same rule the sale receipt follows (#2245).
    paper_settings, _note = paper_identity(db, SALE_RETURN, ret.id, settings, db.get(Branch, ret.branch_id))
    # A return receipt names the original sale (Executive Regulations art. 42) and carries its own UUID and QR: the
    # return is a document of its own, submitted with referenceUUID pointing at the sale (#1774).
    eta = return_receipt_eta(db, ret, paper_settings)
    pdf_bytes = build_return_receipt_pdf(ret, paper_settings, eta=eta)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=RET-{ret.id:05d}.pdf"},
    )


def list_returns(db: Session, current_user: User, sale_id: Optional[int], limit: int) -> list:
    q = db.query(SaleReturn).options(joinedload(SaleReturn.sale), joinedload(SaleReturn.user), joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
    if sale_id:
        q = q.filter(SaleReturn.sale_id == sale_id)
    if not is_owner(current_user) and current_user.branch_id:
        q = q.filter(SaleReturn.branch_id == current_user.branch_id)
    rows = q.order_by(SaleReturn.created_at.desc()).limit(limit).all()
    blocks = _return_shop_blocks(db, rows)
    return [_serialize_return(r, shop=blocks[r.id]) for r in rows]


def _return_request_out(req: ReturnApprovalRequest, db: Session) -> dict:
    requester = db.get(User, req.requested_by)
    decider = db.get(User, req.decided_by) if req.decided_by else None
    return {
        "id": req.id,
        "branch_id": req.branch_id,
        "sale_id": req.sale_id,
        "customer_id": getattr(req, "customer_id", None),
        "invoice_number": (db.get(Sale, req.sale_id).invoice_number if req.sale_id and db.get(Sale, req.sale_id) else ""),
        "status": req.status,
        "refund_method": req.refund_method,
        "reason": req.reason or "",
        "total": money_float(D(req.total)),
        # the three figures the owner signs: the return's whole value, the cash that leaves the drawer, and the debt
        # it cancels. A row written before #2041 stored only the cash, so its value falls back to that and its debt to 0.
        "refund_value": money_float(D(req.refund_value)) if req.refund_value is not None else money_float(D(req.total)),
        "cash_out": money_float(D(req.total)),
        "debt_cancelled": money_float(D(req.debt_cancelled)) if req.debt_cancelled is not None else 0.0,
        "lines": json.loads(req.lines or "[]"),
        "requested_by": {"id": req.requested_by,
                         "en": requester.full_name_en if requester else "", "ar": requester.full_name_ar if requester else ""},
        "decided_by": ({"id": req.decided_by, "en": decider.full_name_en, "ar": decider.full_name_ar}
                       if decider else None),
        "decision_note": req.decision_note or "",
        "decided_at": req.decided_at.isoformat() if req.decided_at else None,
        "sale_return_id": req.sale_return_id,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    }


def list_return_approval_requests(db: Session, current_user: User, status: Optional[str] = None, limit: int = 60) -> list:
    """The owner sees every return waiting for a decision; anyone else sees the ones they asked for."""
    q = db.query(ReturnApprovalRequest)
    if not is_owner(current_user):
        q = q.filter(ReturnApprovalRequest.requested_by == current_user.id)
    elif current_user.branch_id:
        q = q.filter(ReturnApprovalRequest.branch_id == current_user.branch_id)
    if status:
        q = q.filter(ReturnApprovalRequest.status == status)
    rows = q.order_by(ReturnApprovalRequest.created_at.desc()).limit(limit).all()
    return [_return_request_out(r, db) for r in rows]


def _quote_return_total(db: Session, items: list, branch_id: Optional[int] = None,
                        linked_sale_id: Optional[int] = None) -> Decimal:
    """What these stored lines price at right now, without touching stock, cash or a shift.

    A line that carries its own unit price (the till quoted one, or a pharmacist set it) keeps that price; a line
    without one follows the medicine's current selling price, which is why an approval has to re-quote: the price can
    move between the request and the decision."""
    from app.shared.services import get_settings_dict  # local import: shared services imports pos

    total = Decimal("0")
    settings = get_settings_dict(db)
    # what earlier lines of this same request have already claimed off the sale lines, per medicine: the execute
    # path walks the open sale lines with the same running count, so the quote has to walk them the same way
    taken: dict = {}
    for line in items:
        med = db.get(Medicine, line.medicine_id)
        if med is None:
            raise ApiError(404, "medicine_not_found", f"Medicine #{line.medicine_id} not found.")
        unit = (line.unit or "box").lower()
        tpb = tablets_per_box(med)
        strips = max(1, med.strips_per_box or 1)
        # The catalogue's price is a net and the customer pays the VAT inside it, exactly as the execute path
        # prices it: two routes answering with two different figures for one return is the defect this quote
        # exists to avoid (#2074).
        if unit == "strip":
            shelf_net = D(med.selling_price) / D(strips)
        elif unit == "tablet":
            shelf_net = D(med.selling_price) / D(tpb)
        else:
            shelf_net = D(med.selling_price)
        default_price = shelf_net * (Decimal("1") + _medicine_tax_rate(settings, med))
        if line.unit_price is not None:
            # a price the till quoted or the pharmacist typed is the money the customer leaves with, and the
            # execute path lets it stand over the shelf: quoting the shelf here would refuse the approval of a
            # return the counter already priced
            total += money_round(D(line.unit_price) * D(line.quantity))
            continue
        if linked_sale_id is not None and branch_id is not None:
            # the same figure the return will pay: the sale line's share of what was paid, pro-rated to the tablets
            # coming back. A quote that reads the shelf while the write reads the line tells the cashier one number
            # and pays another (#2387).
            tablets = _quantity_in_tablets(line.quantity, unit, med)
            source = _newest_line_for(_open_sale_lines(db, branch_id, med.id, linked_sale_id), tablets)
            if source is not None:
                src_sale, src_item, _left = source
                total += _paid_share_for_quantity(src_sale, src_item, tablets)
                continue
        if linked_sale_id is None and branch_id is not None:
            # A return with no invoice behind it is priced from the sale lines it consumes, oldest first, exactly as
            # the execute path prices it (`_no_invoice_amount`, #2089, #2223). Reading the shelf here instead made
            # the approval refuse a return the till had already quoted: a 3 x 64.60 return was approved at 193.80
            # and re-quoted at 3 x 68.00 the moment the owner said yes, so nothing was ever paid (#2784).
            tablets = _quantity_in_tablets(line.quantity, unit, med)
            fifo_amount = _no_invoice_amount(db, branch_id, med, tablets, taken.get(med.id, 0))
            taken[med.id] = taken.get(med.id, 0) + tablets
            if fifo_amount is not None:
                total += fifo_amount
                continue
        total += money_round(default_price * D(line.quantity))
    return money_round(total)


def approve_return_approval_request(db: Session, current_user: User, request_id: int, note: str = "") -> dict:
    """The owner approves a return above the limit: the return the pharmacist asked for is executed, in their name,
    and the audit names the owner who approved it."""
    if not is_owner(current_user):
        raise ApiError(403, "return_request_decide_forbidden", "Only the owner decides on a return above the limit.")
    with WRITE_LOCK:
        req = (db.query(ReturnApprovalRequest).filter(ReturnApprovalRequest.id == request_id)
               .with_for_update().first())
        if not req:
            raise ApiError(404, "return_request_not_found", "Return request not found.")
        if req.status != "pending":
            raise ApiError(400, "return_request_decided", "This return request was already decided.")
        requester = db.get(User, req.requested_by)
        if requester is None:
            raise ApiError(409, "return_request_requester_missing", "The person who asked for this return no longer exists.")
        stored_lines = json.loads(req.lines or "[]")
        # Which route asked for this return decides how it is executed: the invoice's own route stores sale items, and
        # a return asked for through /api/returns stores medicine lines. Reading the shape here keeps both able to be
        # approved, instead of one of them failing validation at the moment the owner says yes (#2387).
        if req.sale_id and stored_lines and "sale_item_id" in stored_lines[0]:
            # a return against an invoice: priced by the invoice itself, so what the owner signs is the cash that leaves
            # the drawer, and create_return refuses if that figure moved
            sale_payload = SaleReturnCreate(items=stored_lines, reason=req.reason or "",
                                            idempotency_key=f"returnreq-{req.id}")
            result = create_return(db, requester, req.sale_id, sale_payload, idem_key=f"returnreq-{req.id}",
                                   approved_by=current_user, approved_cash=money_round(D(req.total)),
                                   approved_refund_value=(money_round(D(req.refund_value))
                                                          if req.refund_value is not None else None))
            req.status, req.decided_by, req.decided_at = "approved", current_user.id, clock.now()
            req.decision_note = (note or "").strip()[:255]
            req.sale_return_id = result["id"]
            log_audit(db, "RETURN_APPROVAL_APPROVED", "return_approval_request", str(req.id),
                      f"Owner {current_user.username} approved return {result.get('return_number', result['id'])} on invoice "
                      f"{result.get('invoice_number', '')} requested by {requester.username}: "
                      f"{money_float(D(req.total)):.2f} EGP out of the drawer", user=current_user, severity="warning")
            db.commit()
            return {"id": req.id, "status": "approved", "sale_return": result}
        payload = ReturnInvoiceCreate(
            branch_id=req.branch_id, sale_id=req.sale_id, customer_id=getattr(req, "customer_id", None),
            refund_method=req.refund_method or "cash",
            reason=req.reason or "", items=stored_lines,
            idempotency_key=f"returnreq-{req.id}",
        )
        # The return is priced again here, so it must pay out what the owner actually approved. A medicine whose
        # price moved since the request, or a balance the customer paid down in the meantime, would take a different
        # amount out of the drawer than the one signed off (half of it, or ten times it), so nothing moves and the
        # owner is shown both figures instead. What was approved is the cash: `total` is what leaves the drawer.
        approved_total = money_round(D(req.total))
        approved_value = money_round(D(req.refund_value)) if req.refund_value is not None else None
        quoted_total = _quote_return_total(db, payload.items, req.branch_id, req.sale_id)
        customer = _named_customer(db, payload.customer_id)
        quoted_cash = money_round(quoted_total - _settle_against_balance(customer, quoted_total))
        # what the owner signed is the return's value, with the cash beside it (#2041): either figure moving between the
        # request and the decision stops the return and shows him both
        if quoted_cash != approved_total or (approved_value is not None and quoted_total != approved_value):
            log_audit(db, "RETURN_APPROVAL_BLOCKED", "return_approval_request", str(req.id),
                      f"Owner approval of request #{req.id} refused: approved for a return worth "
                      f"{money_float(approved_value if approved_value is not None else approved_total):.2f} EGP "
                      f"({money_float(approved_total):.2f} out of the drawer), it is worth {money_float(quoted_total):.2f} "
                      f"EGP now ({money_float(quoted_cash):.2f} out of the drawer) - a price or a customer balance "
                      f"changed after the return was asked for. Nothing was paid.",
                      user=current_user, severity="warning")
            db.commit()
            raise ApiError(
                409, "return_request_amount_changed",
                f"المرتجع ده اتوافق عليه بقيمة {money_float(approved_value if approved_value is not None else approved_total):.2f} جنيه "
                f"({money_float(approved_total):.2f} من الدرج)، لكنه دلوقتي {money_float(quoted_total):.2f} جنيه "
                f"({money_float(quoted_cash):.2f} من الدرج)، فمفيش أي فلوس اتحركت. ارفضه واطلب مرتجع جديد بسعر النهاردة. "
                f"(This return was approved for {money_float(approved_value if approved_value is not None else approved_total):.2f} "
                f"EGP ({money_float(approved_total):.2f} out of the drawer) but is worth {money_float(quoted_total):.2f} EGP "
                f"now ({money_float(quoted_cash):.2f} out of the drawer), so nothing was paid. Reject it and ask for a fresh "
                f"return at today's price.)",
            )
        result = create_return_invoice(db, requester, payload, idem_key=f"returnreq-{req.id}", approved_by=current_user)
        req.status, req.decided_by, req.decided_at = "approved", current_user.id, clock.now()
        req.decision_note = (note or "").strip()[:255]
        req.sale_return_id = result["id"]
        # the money trail states what left the drawer next to what the owner approved; they agree, or the approval
        # above refused, so a reader can check the two figures against each other
        paid = D(result.get("refund_amount") or 0) - D(result.get("debt_part") or 0)
        paid_from = db.get(SaleReturn, result["id"])
        drawer = f" from drawer #{paid_from.shift_id}" if paid_from is not None and paid_from.shift_id else ""
        log_audit(db, "RETURN_APPROVAL_APPROVED", "return_approval_request", str(req.id),
                  f"Owner {current_user.username} approved return RET-{result['id']:05d} requested by "
                  f"{requester.username}: {money_float(paid):.2f} EGP paid{drawer} "
                  f"(requested {money_float(approved_total):.2f} EGP)",
                  user=current_user, severity="warning")
        db.commit()
    return {"id": req.id, "status": "approved", "sale_return": result}


def reject_return_approval_request(db: Session, current_user: User, request_id: int, note: str) -> dict:
    """The owner refuses a return above the limit. Nothing moves: no stock, no cash, no day figure."""
    if not is_owner(current_user):
        raise ApiError(403, "return_request_decide_forbidden", "Only the owner decides on a return above the limit.")
    if not (note or "").strip():
        raise ApiError(400, "return_request_note_required", "Say why the return is refused.")
    with WRITE_LOCK:
        req = (db.query(ReturnApprovalRequest).filter(ReturnApprovalRequest.id == request_id)
               .with_for_update().first())
        if not req:
            raise ApiError(404, "return_request_not_found", "Return request not found.")
        if req.status != "pending":
            raise ApiError(400, "return_request_decided", "This return request was already decided.")
        req.status, req.decided_by, req.decided_at = "rejected", current_user.id, clock.now()
        req.decision_note = note.strip()[:255]
        log_audit(db, "RETURN_APPROVAL_REJECTED", "return_approval_request", str(req.id),
                  f"Owner refused the return of {money_float(D(req.total)):.2f} EGP: {req.decision_note}",
                  user=current_user, severity="warning")
        db.commit()
    return {"id": req.id, "status": "rejected", "decision_note": req.decision_note}
