"""Shift read model: the figures, slips and JSON views of a shift and its drawer.

Pure queries and shaping, no routing. Used by the shift lifecycle, the cash-out service, the daily closing
report and the finance summary. Expected cash = opening cash + cash sales (and the cash part of credit sales) - cash refunds - cash expenses -
cash supplier payments in the shift window; handovers restart the window at the last counted amount.
"""
import json
from typing import Optional

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from decimal import Decimal
from app.core import clock
from app.core.errors import ApiError
from app.core.permissions import (
    can_close_shift,
    can_see_expected_cash,
    can_see_shift_figures,
    is_owner,
)
from app.models import (
    AuditLog, Branch, CashOutRequest, ClaimSettlement, CustomerPayment, DeliveryRemittance, Expense, Sale, SaleItem,
    StatutorySettlement,
    ReturnApprovalRequest, SaleReturn, Shift, ShiftHandover, SupplierPayment, SystemSetting, User,
)
from app.shared.services import D, money_float, money_round

# "purchases" is not here: stock bought for the pharmacy is received against its purchase order, which is what creates
# the batch and moves the inventory. A drawer payment for it paid for goods the stock ledger never saw.
CASH_OUT_CATEGORIES = {"utilities", "maintenance", "other", "rent", "marketing", "supplies", "transport", "hawader"}
CORRECTION_TYPES = {"cash_adjustment", "drawer_short", "drawer_over", "other"}
DEFAULT_CASH_OUT_THRESHOLD = "200"


def resolve_branch(user: User, branch_id: Optional[int], db: Session) -> int:
    bid = branch_id or user.branch_id
    if not is_owner(user) and user.branch_id:
        bid = user.branch_id
    if not bid:
        main = db.query(Branch).filter(Branch.is_main == True).first() or db.query(Branch).first()
        bid = main.id if main else None
    if not bid or not db.query(Branch.id).filter(Branch.id == bid).first():
        raise ApiError(400, "branch_not_found", "Branch not found.")
    return bid


def shift_handovers(db: Session, shift: Shift) -> list:
    return db.query(ShiftHandover).filter(ShiftHandover.shift_id == shift.id).order_by(ShiftHandover.id).all()


def drawer_segment(db: Session, shift: Shift):
    """The drawer is counted again at every handover and at every reopen, so expected cash restarts from the last
    counted amount - the one the person standing at the drawer stated.

    A reopened drawer is a new segment: the money that went into it before the reopen was counted, taken out and
    closed on, so counting it again expects cash the drawer no longer holds (a reopen after 200.00 in and 200.00
    taken out expected 400.00 with 200.00 in the drawer, #2028). The reopen's own counted figure is the baseline; when
    the person reopening did not state one, the segment starts at zero and the third value says so, so the page can
    print "not counted" instead of a zero nobody measured. Three values, not two: every caller that has the segment
    has the answer, and no caller pays a second query for it."""
    last = db.query(ShiftHandover).filter(ShiftHandover.shift_id == shift.id).order_by(ShiftHandover.id.desc()).first()
    reopened = getattr(shift, "reopened_at", None)
    if reopened and (last is None or reopened >= last.created_at):
        stated = shift.reopen_counted_cash is not None
        return reopened, (D(shift.reopen_counted_cash) if stated else Decimal("0")), stated
    if last:
        return last.created_at, D(last.counted_cash), True
    return shift.opened_at, D(shift.opening_cash), True


def shift_window(shift: Shift, start=None):
    return (start or shift.opened_at), (shift.closed_at or clock.now())


def drawer_condition(model, shift: Shift, start, end, time_col=None):
    """Rows whose money moved through this drawer.

    A row tagged with the shift belongs to it, provided it happened inside the drawer segment (a tag can never
    outlive its shift: an id that is reused by a later shift must not pick up old rows, and `start` is never
    before the shift opened). The segment begins at the last handover's count, so a tagged row from an earlier
    segment must not count again: the handover's counted cash already carries it. A row written before
    registers existed (`shift_id` NULL) is counted by branch and the drawer segment's window, which is exactly
    how it was counted then, so an old closed shift still reports the figures it was closed on.
    """
    shift_end = shift.closed_at or clock.now()
    ts = time_col if time_col is not None else model.created_at
    seg_start = start if start is not None else shift.opened_at
    return and_(
        model.branch_id == shift.branch_id,
        or_(and_(model.shift_id == shift.id, ts >= seg_start, ts <= shift_end),
            and_(model.shift_id.is_(None), ts >= seg_start, ts <= end)),
    )


def claim_settlement_condition(shift: Shift, start, end):
    """A cash settlement inside a drawer.

    An open drawer counts only what is tagged to it: an untagged row is the safe, or a row written before drawers were
    recorded, and it is not this till's cash (the daily closing counts it outside the drawers). A closed shift keeps
    the figures it was closed on, so an untagged row inside its window still counts there, which is exactly the rule
    `drawer_condition` documents.
    """
    cond = drawer_condition(ClaimSettlement, shift, start, end)
    if shift.closed_at is None:
        # a settlement taken back is money that left the drawer again, so an open drawer stops counting it (#1981).
        # A closed drawer keeps the figures it was closed on, the same rule as every other row in it.
        cond = and_(cond, ClaimSettlement.shift_id == shift.id, ClaimSettlement.reversed_at.is_(None))
    return cond


def drawers_open_at(db: Session, shift: Shift, start, end) -> list:
    """The branch's shifts that overlap this drawer's segment: the drawers an untagged cash row could belong to."""
    return (
        db.query(Shift)
        .filter(Shift.branch_id == shift.branch_id, Shift.opened_at <= end,
                or_(Shift.closed_at.is_(None), Shift.closed_at >= start))
        .all()
    )


def drawer_counted(db: Session, branch_id: int, ts, shift_id) -> bool:
    """Whether a cash row is counted by a drawer, for the surfaces that list rows instead of one drawer's figures.

    It names a drawer, or exactly one drawer of its branch was open when it was written - the same rule
    `untagged_cash_counts` applies inside a shift (#2228). Two drawers open means office cash and no drawer counted
    it, which is what the daily closing reports as cash outside the drawers.
    """
    if shift_id is not None:
        return True
    if ts is None:
        return False
    open_at = (db.query(Shift.id)
               .filter(Shift.branch_id == branch_id, Shift.opened_at <= ts,
                       or_(Shift.closed_at.is_(None), Shift.closed_at >= ts)).all())
    return len(open_at) == 1


def untagged_cash_counts(drawers: list, ts) -> bool:
    """Whether a cash row with no shift_id belongs to the one drawer that was open when it was written.

    Untagged rows are counted by branch and window (see drawer_condition) so a closed shift keeps the figures it was
    closed on. With two drawers open in one branch that rule charged one office cash expense to both of them: the
    branch's expected cash fell twice for money that left once, and each till closed over by money that was never in
    it. A row written while several drawers were open belongs to none of them - it is office cash, and the daily
    closing reports it as cash outside the drawers - and whoever paid it out of a till names the drawer.
    """
    if ts is None:
        return False
    open_then = [s for s in drawers if s.opened_at <= ts and ts <= (s.closed_at or clock.now())]
    return len(open_then) == 1


def is_split(sale: Sale) -> bool:
    """A sale paid across several tenders has one payment row per leg; a single-tender sale has at most one."""
    return len(sale.payments or []) > 1


def split_cash_in(sale: Sale) -> Decimal:
    """Net drawer cash from a split-tender sale: the cash legs minus the change handed back from the drawer."""
    return sum((D(p.amount) for p in sale.payments if p.method == "cash"), Decimal("0")) - D(sale.change_amount or 0)


def split_method_amounts(sale: Sale) -> dict[str, Decimal]:
    """What a split-tender sale really brought in, per payment rail: each leg, with the wallet fee left out (as for a
    single-tender wallet sale) and the change handed back taken off the cash rail (the same rule split_cash_in uses).
    Counting the legs as tendered would add the change to the day's cash sales and to the gross."""
    out: dict[str, Decimal] = {}
    fee_left = D(sale.wallet_fee or 0)
    for p in sale.payments:
        amt = D(p.amount)
        if p.method == "wallet" and fee_left > 0:
            take = min(amt, fee_left)
            amt -= take
            fee_left -= take
        out[p.method] = out.get(p.method, Decimal("0")) + amt
    change = D(sale.change_amount or 0)
    if change > 0:
        out["cash"] = out.get("cash", Decimal("0")) - change
    return out


def split_return_rails(sale: Sale, refund_total: Decimal, company_part: Decimal, prior_net: Decimal) -> Optional[dict]:
    """How a return on a split-tender sale goes back per rail: its share of each leg the customer paid (the insurer's
    share and the change left out), so the cash leg comes out of the drawer and the card leg goes back to the card.
    Allocated on the running total of the sale's returns, so the returns of one invoice add up to each leg exactly.
    None for a single-tender sale, a door order, or when there is nothing to split (the refund_method rail applies)."""
    if not is_split(sale) or getattr(sale, "cash_at_door", False):
        return None
    legs = {m: a for m, a in split_method_amounts(sale).items() if m != "insurance" and a > 0}
    paid = sum(legs.values(), Decimal("0"))
    if paid <= 0:
        return None

    def alloc(x: Decimal) -> dict:
        x = min(max(x, Decimal("0")), paid)
        out = {m: money_round(a * x / paid) for m, a in legs.items()}
        out[max(legs, key=lambda m: legs[m])] += x - sum(out.values(), Decimal("0"))
        return out

    net = D(refund_total) - D(company_part)
    after, before = alloc(prior_net + net), alloc(prior_net)
    parts = {m: after[m] - before[m] for m in legs}
    return {m: money_float(v) for m, v in parts.items() if v != 0} or None


def return_rails(ret) -> Optional[dict]:
    """The stored per-rail split of a return (see split_return_rails), or None for the single refund_method rail."""
    if not getattr(ret, "rails", None):
        return None
    try:
        return {m: D(v) for m, v in json.loads(ret.rails).items()}
    except (ValueError, AttributeError):
        return None


def return_cash_part(ret) -> Decimal:
    """Drawer cash a return (not on a credit sale) hands back."""
    rails = return_rails(ret)
    if rails is not None:
        return rails.get("cash", Decimal("0"))
    if ret.refund_method == "cash":
        return D(ret.refund_amount) - D(ret.company_part or 0) - D(ret.debt_part or 0)
    return Decimal("0")


def refund_cash_out(sale: Sale) -> Decimal:
    """Cash a whole-invoice refund hands back from the drawer: exactly what the sale put in.

    The money goes back the way it was paid: a split sale refunds each leg on its own rail, so the drawer
    parts only with the cash legs net of the change; counting the invoice total as cash (or nothing, when the
    largest leg was a card) would charge the drawer money it never received, or keep money it already returned.

    A pay-at-the-door delivery only ever put into a drawer what the driver collected and remitted (nothing if it
    never reached the customer); a short collection became the customer's debt, so the refund cannot hand back more."""
    if sale.refund_debt_cancelled is not None:
        # paid-then-refunded sale (credit or pay-at-the-door): the customer gets back everything he paid (down
        # payment or door collection plus the debt payments that settled the rest); only the still-unpaid
        # remainder cancelled debt. The split was stored at refund time, so later payments cannot move it.
        return max(Decimal("0"), D(sale.total_amount) - D(sale.refund_debt_cancelled))
    if getattr(sale, "cash_at_door", False):
        full = max(Decimal("0"), split_cash_in(sale)) if is_split(sale) else (
            D(sale.total_amount) if sale.payment_method == "cash" else credit_down_payment(sale))
        return min(full, D(sale.delivery_collected or 0))
    if is_split(sale):
        return max(Decimal("0"), split_cash_in(sale))
    if sale.payment_method == "cash":
        return D(sale.total_amount)
    return credit_down_payment(sale)


def credit_down_payment(sale: Sale) -> Decimal:
    """Cash the customer handed over on a credit sale: only what covers the invoice stays in the drawer (the rest went back as change)."""
    if sale.payment_method != "credit":
        return Decimal("0")
    return min(D(sale.amount_paid or 0), D(sale.total_amount))


def credit_debt_part(sale: Sale, refund_amount: Decimal, prior_refunds: Decimal) -> Decimal:
    """Part of a return on a credit sale that cancels the customer's unpaid debt: the debt goes first, the rest was paid money."""
    unpaid = D(sale.total_amount) - credit_down_payment(sale)
    return max(Decimal("0"), min(D(refund_amount), unpaid - D(prior_refunds)))


def debt_cancelled(db: Session, sale: Sale, exclude_return_id: Optional[int] = None, skip_whole_refund: bool = False,
                   returns: Optional[list] = None) -> Decimal:
    """Debt that earlier returns (or a whole-invoice refund) of this sale already cancelled.

    Rows written after the split was stored carry their own debt_part; rows from before keep the rule they were
    written with, so old drawer figures never move: credit returns followed the old chain (debt first, prior
    refunds in id order), door-collection returns never touched the shortfall. A whole-invoice refund cancelled
    the rest of the credit debt, or the full door shortfall, when no split was stored. skip_whole_refund is for
    the refund in progress: its status already reads refunded but its split is not stored yet. `returns` lets a
    bulk caller pass the sale's returns (ordered by id) instead of one query per sale."""
    if returns is None:
        returns = (
            db.query(SaleReturn)
            .filter(SaleReturn.sale_id == sale.id)
            .order_by(SaleReturn.id)
            .all()
        )
    if sale.payment_method == "credit":
        cancelled = Decimal("0")
        prior = Decimal("0")
        for r in returns:
            if exclude_return_id is not None and r.id == exclude_return_id:
                continue
            amount = D(r.refund_amount)
            cancelled += D(r.debt_part) if r.debt_part is not None else credit_debt_part(sale, amount, prior)
            prior += amount
        if sale.status == "refunded" and not returns and not skip_whole_refund:
            cancelled += D(sale.refund_debt_cancelled) if sale.refund_debt_cancelled is not None else (
                D(sale.total_amount) - credit_down_payment(sale))
        return cancelled
    if getattr(sale, "cash_at_door", False):
        cancelled = Decimal("0")
        for r in returns:
            if exclude_return_id is not None and r.id == exclude_return_id:
                continue
            if r.debt_part is not None:  # older door returns did not touch the shortfall debt
                cancelled += D(r.debt_part)
        if sale.status == "refunded" and not returns and not skip_whole_refund:
            if sale.refund_debt_cancelled is not None:
                cancelled += D(sale.refund_debt_cancelled)
            elif sale.delivery_status == "delivered":
                from app.modules.pos.delivery_service import expected_cash  # local import: delivery is a leaf here
                cancelled += max(Decimal("0"), expected_cash(sale) - D(sale.delivery_collected or 0))
        return cancelled
    return Decimal("0")


def _open_debts(db: Session, customer_id: int, exclude_return_id: Optional[int] = None,
                skip_refund_sale_id: Optional[int] = None) -> list:
    """Every debt the customer can still owe, oldest debt first: a credit sale's unpaid part and a pay-at-the-door
    sale's short collection (which became customer debt at delivery), minus what returns/refunds cancelled.
    Returns (sale_id, open_debt) pairs ordered by when the debt arose (delivery time for door sales)."""
    from app.modules.pos.delivery_service import expected_cash  # local import: delivery is a leaf here
    sales = (
        db.query(Sale)
        .filter(Sale.customer_id == customer_id, Sale.status.in_(("completed", "refunded")))
        .all()
    )
    # one chunked read for every return of every sale: a long-standing customer must not cost a query per invoice
    returns_by_sale: dict[int, list] = {}
    sale_ids = [sl.id for sl in sales]
    for i in range(0, len(sale_ids), 500):
        for r in (db.query(SaleReturn).filter(SaleReturn.sale_id.in_(sale_ids[i:i + 500]))
                  .order_by(SaleReturn.sale_id, SaleReturn.id).all()):
            returns_by_sale.setdefault(r.sale_id, []).append(r)
    debts = []
    for s in sales:
        if s.payment_method == "credit":
            open_debt = max(Decimal("0"), D(s.total_amount) - credit_down_payment(s))
            when = s.created_at
        elif getattr(s, "cash_at_door", False) and s.delivery_status == "delivered":
            open_debt = max(Decimal("0"), expected_cash(s) - D(s.delivery_collected or 0))
            when = s.delivered_at or s.created_at
        else:
            continue
        open_debt = max(Decimal("0"), open_debt - debt_cancelled(
            db, s, exclude_return_id=exclude_return_id, skip_whole_refund=(s.id == skip_refund_sale_id),
            returns=returns_by_sale.get(s.id, [])))
        if open_debt > 0:
            debts.append((when, s.id, open_debt))
    debts.sort(key=lambda t: (t[0], t[1]))
    return [(sid, open_debt) for _when, sid, open_debt in debts]


def debt_paid_allocation(db: Session, sale: Sale, exclude_return_id: Optional[int] = None) -> Decimal:
    """Debt payments that settled THIS sale's open debt. A customer's payments settle the oldest open debt first
    (the same convention as supplier payments settling the oldest PO); the drawer figures use this allocation
    when a later return/refund splits cash vs cancelled debt, and the stored split keeps past figures from moving."""
    if not sale.customer_id:
        return Decimal("0")
    # skip_refund_sale_id: a refund in progress already flipped the sale's status, and its split is not stored
    # yet, so the historical whole-refund rule must not count as cancelled debt for it
    debts = _open_debts(db, sale.customer_id, exclude_return_id=exclude_return_id, skip_refund_sale_id=sale.id)
    if not debts:
        return Decimal("0")
    from sqlalchemy import func
    paid = D(db.query(func.coalesce(func.sum(CustomerPayment.amount), 0.0)).filter(
        CustomerPayment.customer_id == sale.customer_id).scalar() or 0)
    if paid <= 0:
        return Decimal("0")
    for sid, open_debt in debts:
        take = min(open_debt, paid)
        paid -= take
        if sid == sale.id:
            return take
    return Decimal("0")


def credit_return_cash_part(db: Session, ret: SaleReturn) -> Decimal:
    """Cash handed back for a return on a credit sale (what the customer had paid); the debt part is no cash."""
    if ret.refund_method != "credit" or ret.sale_id is None:
        return Decimal("0")
    if ret.debt_part is not None:  # the split was stored at write time: exact, and later payments cannot move it
        return D(ret.refund_amount) - D(ret.debt_part)
    sale = db.get(Sale, ret.sale_id)
    if sale is None:
        return Decimal("0")
    prior = sum((D(r.refund_amount) for r in db.query(SaleReturn).filter(SaleReturn.sale_id == ret.sale_id, SaleReturn.id < ret.id).all()), Decimal("0"))
    return D(ret.refund_amount) - credit_debt_part(sale, D(ret.refund_amount), prior)


def credit_return_cash_parts(db: Session, returns: list) -> dict:
    """`credit_return_cash_part` for many returns at once: two queries however many returns there are."""
    credit = [r for r in returns if r.refund_method == "credit" and r.sale_id is not None]
    if not credit:
        return {}
    sale_ids = {r.sale_id for r in credit}
    sales = {s.id: s for s in db.query(Sale).filter(Sale.id.in_(sale_ids)).all()}
    by_sale: dict[int, list] = {}
    for r in db.query(SaleReturn.id, SaleReturn.sale_id, SaleReturn.refund_amount).filter(SaleReturn.sale_id.in_(sale_ids)).all():
        by_sale.setdefault(r.sale_id, []).append(r)
    out = {}
    for r in credit:
        if r.debt_part is not None:  # stored split (see credit_return_cash_part)
            out[r.id] = D(r.refund_amount) - D(r.debt_part)
            continue
        sale = sales.get(r.sale_id)
        if sale is None:
            continue
        prior = sum((D(x.refund_amount) for x in by_sale.get(r.sale_id, []) if x.id < r.id), Decimal("0"))
        out[r.id] = D(r.refund_amount) - credit_debt_part(sale, D(r.refund_amount), prior)
    return out


def refund_rails(sale: Sale) -> dict:
    """The rails a whole-invoice refund handed money back on.

    A split sale refunds each leg on its own rail, so a wallet or card statement can be tied to the day. A credit or
    pay-at-the-door sale only ever handed over what the customer actually paid: the rest of the refund cancelled debt
    that never was money, and it stays out of the rails."""
    if is_split(sale):
        return {m: D(v) for m, v in split_method_amounts(sale).items() if m != "insurance" and D(v) != 0}
    if sale.refund_debt_cancelled is not None or getattr(sale, "cash_at_door", False) or sale.payment_method == "credit":
        paid = refund_cash_out(sale)
        return {"cash": paid} if paid > 0 else {}
    return {sale.payment_method: D(sale.total_amount)}


def returns_breakdown(db: Session, returns: list, refunded_sales=()) -> dict:
    """One definition of what a set of returns gave back, and where each pound of it came from.

    A return gives back the value of what came back (`refund_amount`; a whole-invoice refund gives back the invoice).
    That money comes from at most four places, and they always add up to the total:
      cash            what left a drawer
      card/wallet/... the rail a split-tender sale paid the customer back on
      insurance       the insurer's share reversed (`company_part`), which was never the customer's money
      debt_cancelled  the customer's debt cancelled (`debt_part`), which was never money at all
    The day sheet, the shift slip and the profit and loss read this, so no two of them can disagree about what the
    day gave back (#1543)."""
    cash = Decimal("0")
    insurance = Decimal("0")
    debt_cancelled = Decimal("0")
    rails: dict[str, Decimal] = {}
    total = Decimal("0")
    returns = list(returns)
    credit_cash = credit_return_cash_parts(db, returns)
    for ret in returns:
        amount = D(ret.refund_amount)
        total += amount
        company = D(ret.company_part or 0)
        insurance += company
        stored = return_rails(ret)
        if stored is not None:
            for method, value in stored.items():
                if method == "cash":
                    cash += D(value)
                elif D(value) != 0:
                    rails[method] = rails.get(method, Decimal("0")) + D(value)
            debt_cancelled += D(ret.debt_part or 0)
            continue
        if ret.refund_method == "credit":
            paid = credit_cash.get(ret.id, Decimal("0"))
            cash += paid
            debt_cancelled += amount - company - paid
            continue
        rest = amount - company - D(ret.debt_part or 0)
        debt_cancelled += D(ret.debt_part or 0)
        if ret.refund_method == "cash":
            cash += rest
        elif rest != 0:
            rails[ret.refund_method] = rails.get(ret.refund_method, Decimal("0")) + rest
    for sale in refunded_sales:
        total += D(sale.total_amount)
        debt_cancelled += D(sale.refund_debt_cancelled or 0)
        for method, value in refund_rails(sale).items():
            if method == "cash":
                cash += D(value)
            elif D(value) != 0:
                rails[method] = rails.get(method, Decimal("0")) + D(value)
    by_method = {"cash": cash} if cash != 0 else {}
    for method, value in rails.items():
        by_method[method] = by_method.get(method, Decimal("0")) + value
    return {
        "total": total,
        "cash": cash,
        "insurance": insurance,
        "debt_cancelled": debt_cancelled,
        "by_method": by_method,
        "parts_total": cash + sum(rails.values(), Decimal("0")) + insurance + debt_cancelled,
    }


def shift_figures(db: Session, shift: Shift) -> dict:
    start, opening, baseline_stated = drawer_segment(db, shift)
    start, end = shift_window(shift, start)
    sales = (
        db.query(Sale).options(selectinload(Sale.payments))
        .filter(drawer_condition(Sale, shift, start, end), Sale.status.in_(("completed", "refunded")))
        .all()
    )
    by_method: dict[str, Decimal] = {}
    for s in sales:
        if s.status == "completed":
            if is_split(s):
                # count each tender leg on its own rail (wallet fee and change handed back left out)
                for method, amt in split_method_amounts(s).items():
                    by_method[method] = by_method.get(method, Decimal("0")) + amt
            else:
                by_method[s.payment_method] = by_method.get(s.payment_method, Decimal("0")) + D(s.total_amount)
    # a pay-at-the-door delivery takes no cash at the till: that money arrives later, with the driver's remittance
    till_sales = [s for s in sales if not s.cash_at_door]
    cash_sales = sum((D(s.total_amount) for s in till_sales if s.payment_method == "cash" and not is_split(s)), Decimal("0"))
    cash_sales += sum((credit_down_payment(s) for s in till_sales), Decimal("0"))
    cash_sales += sum((split_cash_in(s) for s in till_sales if is_split(s)), Decimal("0"))

    # cash handed back for refunds during this shift (the sale itself may belong to an earlier shift)
    refund_rows = (
        db.query(AuditLog.entity_id)
        .filter(AuditLog.action == "SALE_REFUNDED", AuditLog.created_at >= start, AuditLog.created_at <= end)
        .all()
    )
    refund_ids = [int(r[0]) for r in refund_rows if str(r[0]).isdigit()]
    refunds_cash = Decimal("0")
    if refund_ids:
        refunded = db.query(Sale).options(selectinload(Sale.payments)).filter(
            Sale.id.in_(refund_ids), Sale.branch_id == shift.branch_id,
            # a whole-invoice refund comes out of the drawer that handed the money back, which can be a different
            # drawer than the one that made the sale. Rows refunded before registers existed keep the old rule.
            or_(Sale.refund_shift_id == shift.id,
                and_(Sale.refund_shift_id.is_(None),
                     or_(Sale.shift_id == shift.id, Sale.shift_id.is_(None))))).all()
        refunds_cash = sum((refund_cash_out(s) for s in refunded), Decimal("0"))

    # returns made in this shift (partial or full): money goes back the way the sale was paid
    returns = db.query(SaleReturn).filter(drawer_condition(SaleReturn, shift, start, end)).all()
    returns_parts = returns_breakdown(db, returns)
    returns_total = returns_parts["total"]
    refunds_cash += returns_parts["cash"]
    # the sales total of this shift is net of returns on its own invoices that are still open
    shift_sale_ids = {s.id for s in sales if s.status == "completed"}
    for r in returns:
        if r.sale_id is None or r.sale_id in shift_sale_ids:
            rails = return_rails(r)
            for m, v in (rails.items() if rails is not None else [(r.refund_method, D(r.refund_amount) - D(r.company_part or 0))]):
                by_method[m] = by_method.get(m, Decimal("0")) - v
            if D(r.company_part or 0) > 0:  # the insurer's part of the refund comes off the insurance rail, not the drawer
                by_method["insurance"] = by_method.get("insurance", Decimal("0")) - D(r.company_part)

    # an untagged cash row is this drawer's only when it was the one drawer open when the row was written
    drawers = drawers_open_at(db, shift, start, end)
    expenses_cash = sum(
        (D(e.amount) for e in db.query(Expense).filter(
            drawer_condition(Expense, shift, start, end), Expense.payment_method == "cash",
            Expense.category != "supplier_payment").all()
         if e.shift_id is not None or untagged_cash_counts(drawers, e.created_at)),
        Decimal("0"),
    )
    supplier_cash = sum(
        (D(p.amount) for p in db.query(SupplierPayment).filter(
            SupplierPayment.payment_method == "cash",
            # rows written before the branch column existed (NULL) keep counting everywhere until backfilled
            or_(drawer_condition(SupplierPayment, shift, start, end, time_col=SupplierPayment.paid_at),
                and_(SupplierPayment.branch_id.is_(None), SupplierPayment.shift_id.is_(None),
                     SupplierPayment.paid_at >= start, SupplierPayment.paid_at <= end))).all()
         if p.shift_id is not None or untagged_cash_counts(drawers, p.paid_at)),
        Decimal("0"),
    )
    debt_cash = sum((D(p.amount) for p in db.query(CustomerPayment).filter(
        drawer_condition(CustomerPayment, shift, start, end), CustomerPayment.method == "cash").all()), Decimal("0"))
    # cash the driver handed over from deliveries he collected at the door (the invoice itself was not drawer cash)
    remit_cash = sum((D(r.amount) for r in db.query(DeliveryRemittance).filter(
        drawer_condition(DeliveryRemittance, shift, start, end)).all()), Decimal("0"))
    # cash a company handed over for its claims at this counter: it is in the drawer, so the count must expect it.
    # A settlement with no drawer (a transfer, the safe, or anything recorded before drawers were recorded) is not here.
    settle_cash = sum((D(s.amount) for s in db.query(ClaimSettlement).filter(
        claim_settlement_condition(shift, start, end), ClaimSettlement.method == "cash").all()), Decimal("0"))
    # cash paid to the insurance and tax authority out of this till: it left the drawer like a cash expense, so the
    # count must expect less. A bank remittance carries no drawer and is not here.
    statutory_cash = sum(
        (D(s.amount) for s in db.query(StatutorySettlement).filter(
            drawer_condition(StatutorySettlement, shift, start, end, time_col=StatutorySettlement.paid_at),
            StatutorySettlement.payment_method == "cash").all()
         if s.shift_id is not None or untagged_cash_counts(drawers, s.paid_at)),
        Decimal("0"),
    )
    expected = money_round(opening + cash_sales + debt_cash + remit_cash + settle_cash - refunds_cash - expenses_cash
                           - supplier_cash - statutory_cash)
    return {
        "invoices": sum(1 for s in sales if s.status == "completed"),
        # what the till actually rang, before returns: the slip has to show it beside the net, or "1 invoice,
        # 46.00" for a shift that rang four invoices and 161.00 reads as a drawer that lost money (#1613)
        "invoices_rung": len(sales),
        "gross_sales": money_float(sum((D(s.total_amount) for s in sales), Decimal("0"))),
        "sales_total": money_float(sum(by_method.values(), Decimal("0"))),
        "by_method": [{"method": k, "amount": money_float(v)} for k, v in sorted(by_method.items())],
        # false only for a reopened drawer whose count nobody stated: the page says the baseline was not counted
        # instead of printing a zero nobody measured (#2028)
        "drawer_baseline_stated": baseline_stated,
        "cash_sales": money_float(cash_sales),
        "cash_debt_collections": money_float(debt_cash),
        "cash_delivery_remittances": money_float(remit_cash),
        "cash_claim_settlements": money_float(settle_cash),
        "cash_refunds": money_float(refunds_cash),
        "returns_total": money_float(returns_total),
        "returns_cash": money_float(returns_parts["cash"]),
        "returns_insurance": money_float(returns_parts["insurance"]),
        "returns_debt_cancelled": money_float(returns_parts["debt_cancelled"]),
        "cash_expenses": money_float(expenses_cash),
        "cash_supplier_payments": money_float(supplier_cash),
        "cash_statutory_settlements": money_float(statutory_cash),
        "expected_cash": money_float(expected),
        # what the drawer held when its segment began: the shift's float, or the cash counted at the last handover.
        # `expected` is built from this number, so any block that explains `expected` has to start from it too (#2226)
        "opening_cash": money_float(opening),
    }


def figures_by_person(db: Session, shift: Shift) -> list:
    """Owner only: cash in and out of the drawer during the shift, per person, with the sessions they worked under."""
    start, opening, _baseline_stated = drawer_segment(db, shift)
    start, end = shift_window(shift, start)
    acc: dict[int, dict] = {}

    def row(uid, sid):
        r = acc.setdefault(uid, {"user_id": uid, "session_ids": set(), "cash_sales": Decimal("0"), "cash_refunds": Decimal("0"),
                                 "cash_expenses": Decimal("0"), "cash_supplier_payments": Decimal("0"),
                                 "cash_delivery_remittances": Decimal("0"), "cash_debt_collections": Decimal("0"),
                                 "cash_claim_settlements": Decimal("0")})
        if sid:
            r["session_ids"].add(sid)
        return r

    for sl in db.query(Sale).options(selectinload(Sale.payments)).filter(
            drawer_condition(Sale, shift, start, end), Sale.status.in_(("completed", "refunded"))).all():
        if sl.cash_at_door:  # collected by the driver: it shows up when he remits it, below
            continue
        if is_split(sl):
            row(sl.cashier_id, sl.session_id)["cash_sales"] += split_cash_in(sl)
        elif sl.payment_method == "cash":
            row(sl.cashier_id, sl.session_id)["cash_sales"] += D(sl.total_amount)
        elif sl.payment_method == "credit":
            down = credit_down_payment(sl)
            if down > 0:
                row(sl.cashier_id, sl.session_id)["cash_sales"] += down
    refund_logs = [a for a in db.query(AuditLog).filter(AuditLog.action == "SALE_REFUNDED", AuditLog.created_at >= start,
                                                        AuditLog.created_at <= end).all()
                   if str(a.entity_id).isdigit() and a.user_id is not None]
    refunded = {s.id: s for s in db.query(Sale).options(selectinload(Sale.payments)).filter(
        Sale.id.in_({int(a.entity_id) for a in refund_logs}), Sale.branch_id == shift.branch_id).all()} if refund_logs else {}
    for a in refund_logs:
        sl = refunded.get(int(a.entity_id))
        # the refund is this drawer's only when this drawer paid it (older rows: when the sale was made here)
        if sl and ((sl.refund_shift_id is not None and sl.refund_shift_id != shift.id)
                   or (sl.refund_shift_id is None and sl.shift_id is not None and sl.shift_id != shift.id)):
            continue
        if sl:
            row(a.user_id, a.session_id)["cash_refunds"] += refund_cash_out(sl)
    drawers = drawers_open_at(db, shift, start, end)  # the same untagged-row rule shift_figures uses
    for e in db.query(Expense).filter(drawer_condition(Expense, shift, start, end), Expense.payment_method == "cash",
                                      Expense.category != "supplier_payment").all():
        if e.recorded_by and (e.shift_id is not None or untagged_cash_counts(drawers, e.created_at)):
            row(e.recorded_by, e.session_id)["cash_expenses"] += D(e.amount)
    # a return is charged to the drawer it was paid out of, exactly like shift_figures counts it: in a branch with
    # two drawers open, the per-person breakdown used to charge both drawers for one cash return
    for rt in db.query(SaleReturn).filter(drawer_condition(SaleReturn, shift, start, end)).all():
        row(rt.user_id, None)["cash_refunds"] += return_cash_part(rt)
    credit_rets = db.query(SaleReturn).filter(drawer_condition(SaleReturn, shift, start, end),
                                              SaleReturn.refund_method == "credit").all()
    parts = credit_return_cash_parts(db, credit_rets)
    for rt in credit_rets:
        part = parts.get(rt.id, Decimal("0"))
        if part > 0:
            row(rt.user_id, None)["cash_refunds"] += part
    for rm in db.query(DeliveryRemittance).filter(drawer_condition(DeliveryRemittance, shift, start, end)).all():
        row(rm.user_id, None)["cash_delivery_remittances"] += D(rm.amount)
    # money that came into the drawer but is not a sale: a customer paying off his debt, and a company paying for its
    # claims. shift_figures counts both in the drawer's expected cash, so the person who took them has to show them,
    # or the per-person rows stop adding up to the drawer they belong to.
    for cp in db.query(CustomerPayment).filter(drawer_condition(CustomerPayment, shift, start, end),
                                               CustomerPayment.method == "cash").all():
        row(cp.user_id, None)["cash_debt_collections"] += D(cp.amount)
    # only the settlement tagged to this drawer: a row with no shift_id is the safe or a row written before drawers
    # were recorded, and it is not this till's cash (the daily closing counts it outside the drawers)
    for st in db.query(ClaimSettlement).filter(claim_settlement_condition(shift, start, end),
                                               ClaimSettlement.method == "cash").all():
        row(st.user_id, None)["cash_claim_settlements"] += D(st.amount)
    # the same predicate shift_figures uses: a payment tagged with another drawer of the same branch must not be
    # charged to this one, or the persons no longer add up to the drawer they belong to
    for p in db.query(SupplierPayment).filter(
            SupplierPayment.payment_method == "cash",
            or_(drawer_condition(SupplierPayment, shift, start, end, time_col=SupplierPayment.paid_at),
                and_(SupplierPayment.branch_id.is_(None), SupplierPayment.shift_id.is_(None),
                     SupplierPayment.paid_at >= start, SupplierPayment.paid_at <= end))).all():
        if p.paid_by and (p.shift_id is not None or untagged_cash_counts(drawers, p.paid_at)):
            row(p.paid_by, p.session_id)["cash_supplier_payments"] += D(p.amount)
    users = {u.id: u for u in db.query(User).filter(User.id.in_(list(acc))).all()} if acc else {}
    out = []
    for uid, r in sorted(acc.items()):
        net = (r["cash_sales"] + r["cash_delivery_remittances"] + r["cash_debt_collections"] + r["cash_claim_settlements"]
               - r["cash_refunds"] - r["cash_expenses"] - r["cash_supplier_payments"])
        out.append({"user_id": uid, "name": person_name(users.get(uid)), "session_ids": sorted(r["session_ids"]),
                    "cash_sales": money_float(r["cash_sales"]), "cash_refunds": money_float(r["cash_refunds"]),
                    "cash_expenses": money_float(r["cash_expenses"]),
                    "cash_supplier_payments": money_float(r["cash_supplier_payments"]),
                    "cash_delivery_remittances": money_float(r["cash_delivery_remittances"]),
                    "cash_debt_collections": money_float(r["cash_debt_collections"]),
                    "cash_claim_settlements": money_float(r["cash_claim_settlements"]), "net": money_float(net)})
    return out


def person_name(u: Optional[User]) -> dict:
    return {"en": u.full_name_en if u else "", "ar": u.full_name_ar if u else ""}


def handover_out(h: ShiftHandover, owner: bool) -> dict:
    d = {"id": h.id, "from": person_name(h.from_user), "to": person_name(h.to_user),
         "at": h.created_at.isoformat() if h.created_at else None}
    if owner:  # the owner alone sees the numbers; everyone else counted blind
        d.update(counted_cash=h.counted_cash, expected_cash=h.expected_cash, difference=h.difference,
                 reason=h.reason, notes=h.notes)
    return d


def _cash_out_row(e: Expense) -> dict:
    return {"id": e.id, "at": e.created_at.isoformat() if e.created_at else None, "category": e.category,
            "description": e.description, "amount": e.amount, "reference_no": e.reference_no or "",
            "by": person_name(e.recorder), "by_id": e.recorded_by}


def cash_outs(db: Session, shift: Shift) -> list:
    end = shift.closed_at or clock.now()
    rows = (
        db.query(Expense).options(joinedload(Expense.recorder))
        .filter(drawer_condition(Expense, shift, shift.opened_at, end), Expense.payment_method == "cash",
                Expense.category != "supplier_payment")
        .order_by(Expense.id).all()
    )
    return [_cash_out_row(e) for e in rows]


def prefetch_shift_lists(db: Session, shifts: list) -> dict:
    """Handovers and cash-outs of many shifts in two queries (a history list must not cost two per row).

    Returns {shift_id: {"handovers": [...], "cash_outs": [...]}}, the same rows `shift_handovers` and `cash_outs`
    give one shift at a time (same drawer_condition, applied here in memory)."""
    out = {s.id: {"handovers": [], "cash_outs": []} for s in shifts}
    if not shifts:
        return out
    for h in (db.query(ShiftHandover).options(joinedload(ShiftHandover.from_user), joinedload(ShiftHandover.to_user))
              .filter(ShiftHandover.shift_id.in_(list(out))).order_by(ShiftHandover.id).all()):
        out[h.shift_id]["handovers"].append(h)
    now = clock.now()
    lo = min(s.opened_at for s in shifts)
    exps = (db.query(Expense).options(joinedload(Expense.recorder))
            .filter(Expense.branch_id.in_({s.branch_id for s in shifts}), Expense.payment_method == "cash",
                    Expense.category != "supplier_payment", Expense.created_at >= lo).order_by(Expense.id).all())
    for s in shifts:
        end = s.closed_at or now
        for e in exps:
            ts = e.created_at
            if e.branch_id != s.branch_id or ts is None:
                continue
            if (e.shift_id == s.id and s.opened_at <= ts <= end) or (e.shift_id is None and s.opened_at <= ts <= end):
                out[s.id]["cash_outs"].append(_cash_out_row(e))
    return out


def cash_out_threshold(db: Session) -> Decimal:
    row = db.query(SystemSetting).filter(SystemSetting.key == "cash_out_approval_threshold").first()
    try:
        return D(row.value if row and str(row.value).strip() != "" else DEFAULT_CASH_OUT_THRESHOLD)
    except Exception:
        return D(DEFAULT_CASH_OUT_THRESHOLD)


def cash_out_requests_out(db: Session, shift: Shift, user: User) -> list:
    """The owner sees every pending request, everybody else only their own."""
    q = db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift.id, CashOutRequest.status == "pending")
    if not can_see_expected_cash(user):
        q = q.filter(CashOutRequest.requested_by == user.id)
    return [{"id": r.id, "at": r.created_at.isoformat() if r.created_at else None, "category": r.category,
             "description": r.description, "amount": r.amount, "reference_no": r.reference_no or "",
             "by": person_name(r.requester), "by_id": r.requested_by, "status": r.status} for r in q.order_by(CashOutRequest.id).all()]


def all_cash_out_requests(db: Session, shift: Shift) -> list:
    """Owner print: every cash-out request of the shift with how it ended."""
    rows = db.query(CashOutRequest).filter(CashOutRequest.shift_id == shift.id).order_by(CashOutRequest.id).all()
    users = {u.id: u for u in db.query(User).filter(User.id.in_([r.decided_by for r in rows if r.decided_by])).all()} if rows else {}
    return [{"id": r.id, "at": r.created_at.isoformat() if r.created_at else None, "category": r.category,
             "description": r.description, "amount": r.amount, "reference_no": r.reference_no or "",
             "by": person_name(r.requester), "status": r.status, "decided_by": person_name(users.get(r.decided_by)) if r.decided_by else None,
             "decision_note": r.decision_note or ""} for r in rows]


def pending_return_requests(db: Session, shift: Shift) -> list:
    """Returns asked for at this drawer and still waiting for the owner (#2013).

    The money is still in the drawer and the customer has already gone home: a slip that does not print this line
    closes the shift looking balanced while the shop owes it. Nothing here moves money - it is what the drawer owes.
    """
    rows = (db.query(ReturnApprovalRequest)
            .filter(ReturnApprovalRequest.shift_id == shift.id, ReturnApprovalRequest.status == "pending")
            .order_by(ReturnApprovalRequest.id).all())
    out = []
    for r in rows:
        sale = db.get(Sale, r.sale_id) if r.sale_id else None
        out.append({
            "id": r.id,
            "at": r.created_at.isoformat() if r.created_at else None,
            "requested_by": person_name(db.get(User, r.requested_by)),
            "amount": money_float(D(r.total)),
            "refund_method": r.refund_method or "cash",
            "invoice_number": (getattr(sale, "invoice_number", "") or "") if sale is not None else "",
            "reason": r.reason or "",
        })
    return out


def returns_paid_here_from_another_shift(db: Session, shift: Shift) -> list:
    """Returns this drawer paid for a request an earlier drawer took (#2013).

    The refund comes out of this shift's cash, but the customer was asked for it at another till. Without the origin
    line the slip reads as if this shift sold and refunded it itself, and the earlier drawer closes owing nothing.
    """
    rows = (db.query(ReturnApprovalRequest, SaleReturn)
            .join(SaleReturn, SaleReturn.id == ReturnApprovalRequest.sale_return_id)
            .filter(ReturnApprovalRequest.status == "approved", SaleReturn.shift_id == shift.id,
                    or_(ReturnApprovalRequest.shift_id.is_(None), ReturnApprovalRequest.shift_id != shift.id))
            .order_by(ReturnApprovalRequest.id).all())
    return [{"id": r.id, "from_shift_id": r.shift_id, "amount": money_float(D(r.total)),
             "sale_return_id": r.sale_return_id,
             "decided_at": r.decided_at.isoformat() if r.decided_at else None} for r, _ret in rows]


def slip_top_items(db: Session, shift: Shift, limit: int = 5) -> list:
    """Best-selling medicines of the drawer segment, by kept revenue (completed sales only; refunded invoices
    are what the returns_total line is for). Names only: the slip is printed and forwarded."""
    start, _opening, _baseline_stated = drawer_segment(db, shift)
    start, end = shift_window(shift, start)
    rows = (
        db.query(SaleItem.medicine_name_en, SaleItem.medicine_name_ar, func.sum(SaleItem.line_total))
        .join(Sale, SaleItem.sale_id == Sale.id)
        .filter(drawer_condition(Sale, shift, start, end), Sale.status == "completed")
        .group_by(SaleItem.medicine_name_en, SaleItem.medicine_name_ar)
        .order_by(func.sum(SaleItem.line_total).desc())
        .limit(limit)
        .all()
    )
    return [{"name_en": r[0], "name_ar": r[1] or "", "total": money_float(D(r[2]))} for r in rows]


def returns_not_sellable(db: Session, shift: Shift) -> dict:
    """What this drawer refunded for goods that came back damaged, opened or expired (#2014)."""
    from app.models import SaleReturnItem
    count, amount = (db.query(func.count(SaleReturnItem.id), func.coalesce(func.sum(SaleReturnItem.amount), 0))
                     .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
                     .filter(SaleReturn.shift_id == shift.id, SaleReturnItem.condition.isnot(None),
                             SaleReturnItem.condition != "sellable").one())
    return {"not_sellable_count": int(count or 0), "not_sellable_amount": money_float(D(str(amount or 0)))}


def close_slip(db: Session, shift: Shift, fig: dict, closed_by: dict, owner: bool) -> dict:
    pending = pending_return_requests(db, shift)
    earlier = returns_paid_here_from_another_shift(db, shift)
    slip = {
        "shift_id": shift.id, "branch_name_en": shift.branch.name_en if shift.branch else "", "branch_name_ar": shift.branch.name_ar if shift.branch else "",
        "register_name": shift.register.name if shift.register else "",
        "opened_at": shift.opened_at.isoformat() if shift.opened_at else None,
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else None, "opened_by": person_name(shift.opener),
        "closed_by": closed_by, "invoices": fig["invoices"], "sales_total": fig["sales_total"],
        "by_method": fig["by_method"], "counted_cash": shift.counted_cash, "notes": shift.notes,
        "cash_outs": cash_outs(db, shift),
        # the staff copy shows what was sold and handed back, never what the drawer should hold
        # what the customers gave back, not what left the drawer: the cash is one part of it (cash_refunds), the
        # insurer's share and the debt cancelled are the others, and the three add up to returns_total (#1543)
        "returns_total": fig["returns_total"], "top_items": slip_top_items(db, shift),
        "invoices_rung": fig["invoices_rung"], "gross_sales": fig["gross_sales"],
        "returns": {"total": fig["returns_total"], "cash": fig["returns_cash"],
                    "insurance": fig["returns_insurance"], "debt_cancelled": fig["returns_debt_cancelled"],
                    # the units this drawer took back that did not go onto the sellable shelf (#2014): the slip says
                    # so, because the refund is in the drawer's cash and the stock is not on its shelf
                    **returns_not_sellable(db, shift)},
        # a return still waiting for the owner is money the drawer is holding and owes the customer. The slip prints
        # it, so a shift cannot close "balanced" with the customer's money inside it (#2013). It is on both copies:
        # the person who asked for the return needs to see it did not go through.
        "pending_returns": {"count": len(pending),
                            "total": money_float(sum((D(r["amount"]) for r in pending), Decimal("0"))),
                            "items": pending},
        # a return this drawer paid for that an earlier drawer asked for: the refund is in this shift's cash, and the
        # slip says where it came from instead of reading as this shift's own return (#2013)
        "returns_from_earlier_shifts": earlier,
    }
    if owner:
        slip.update(opening_cash=shift.opening_cash, expected_cash=shift.expected_cash, difference=shift.difference,
                    difference_reason=shift.difference_reason, cash_sales=fig["cash_sales"], cash_refunds=fig["cash_refunds"],
                    by_person=figures_by_person(db, shift), cash_out_requests=all_cash_out_requests(db, shift),
                    # every line the drawer is made of, so the printed sheet adds up to Expected in front of the
                    # reader instead of asking them to take the total on trust (#1613)
                    drawer={"opening": money_float(D(str(shift.opening_cash))),
                            # a drawer counted at a handover starts from that count, not from the shift's float: the
                            # cash the outgoing person handed over is the difference, and without this line the block
                            # printed an expected it could not add up to - 636.00 against components of 368.00 after
                            # one handover (#2226)
                            "handover_in": money_float(money_round(D(str(fig.get("opening_cash", shift.opening_cash)))
                                                                   - D(str(shift.opening_cash)))),
                            "handovers": db.query(ShiftHandover).filter(ShiftHandover.shift_id == shift.id).count(),
                            "cash_sales": fig["cash_sales"],
                            "other_cash_in": money_float(D(str(fig["cash_debt_collections"]))
                                                         + D(str(fig["cash_delivery_remittances"]))
                                                         + D(str(fig["cash_claim_settlements"]))),
                            "refunds_cash": fig["cash_refunds"], "expenses_cash": fig["cash_expenses"],
                            "supplier_cash": fig["cash_supplier_payments"],
                            "statutory_cash": fig["cash_statutory_settlements"],
                            "expected": fig["expected_cash"]})
    return slip


def shift_out(db: Session, shift: Shift, user: User, with_figures: bool = True, pre: Optional[dict] = None) -> dict:
    owner = can_see_expected_cash(user)
    data = {
        "id": shift.id,
        "branch_id": shift.branch_id,
        "branch_name_en": shift.branch.name_en if shift.branch else "",
        "branch_name_ar": shift.branch.name_ar if shift.branch else "",
        "register_id": shift.register_id,
        "register_name": shift.register.name if shift.register else "",
        "status": shift.status,
        "opened_at": shift.opened_at.isoformat() if shift.opened_at else None,
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else None,
        "opened_by": person_name(shift.opener),
        "closed_by": person_name(shift.closer),
        "can_close": can_close_shift(user) and shift.status == "open",
        "notes": shift.notes,
        "responsible": person_name(next((m.user for m in shift.members if m.is_responsible), shift.opener)),
        "members": [
            {"id": m.user_id, "name": person_name(m.user), "role": m.user.role if m.user else "", "is_responsible": bool(m.is_responsible)}
            for m in shift.members
        ],
        "locked": shift.status == "closed",
        "handovers": [handover_out(h, owner) for h in (pre["handovers"] if pre is not None else shift_handovers(db, shift))],
        "can_reopen": owner and shift.status == "closed",
    }
    if can_see_shift_figures(user) and with_figures:
        fig = shift_figures(db, shift)
        if not owner:
            for k in ("expected_cash", "cash_sales", "cash_refunds", "cash_expenses", "cash_supplier_payments",
                          "cash_debt_collections", "cash_delivery_remittances", "cash_claim_settlements"):
                fig.pop(k, None)  # the drawer is counted blind
        data["figures"] = fig
        # a boolean, not money: it survives the blind-drawer strip below, so whoever counts the drawer sees that its
        # baseline was never counted (#2028)
        data["drawer_baseline_stated"] = fig["drawer_baseline_stated"]
    if owner and with_figures:
        data["by_person"] = figures_by_person(db, shift)
    if (can_close_shift(user) and with_figures) or owner:
        data["cash_outs"] = pre["cash_outs"] if pre is not None else cash_outs(db, shift)
    if with_figures and shift.status == "open":
        data["cash_out_requests"] = cash_out_requests_out(db, shift, user)
        data["cash_out_threshold"] = money_float(cash_out_threshold(db))
    if owner:
        data["opening_cash"] = shift.opening_cash
        data["expected_cash"] = shift.expected_cash
        data["counted_cash"] = shift.counted_cash
        data["difference"] = shift.difference
        data["difference_reason"] = shift.difference_reason
        data["reopen_reason"] = shift.reopen_reason
        data["reopened_at"] = shift.reopened_at.isoformat() if shift.reopened_at else None
        data["reopened_by"] = person_name(db.get(User, shift.reopened_by)) if shift.reopened_by else None
    return data
