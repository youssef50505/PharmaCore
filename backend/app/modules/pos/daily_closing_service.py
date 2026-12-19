"""Daily closing figures and the export rows: the day's sales, returns, expenses, shift drawer rows, the
reconciliation of counted against recorded cash, and the rows of the exported day sheet.

Moved out of pos/api/daily_closing.py unchanged (a pure move): the router file keeps the two routes and the guards.
All money is Decimal; floats appear only in the JSON output."""

from datetime import date, datetime, timedelta
from typing import Optional

from fastapi.responses import Response
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload, selectinload

from decimal import Decimal
from app.models import AuditLog, Branch, ClaimSettlement, CustomerPayment, DeliveryRemittance, Expense, Sale, SaleReturn, Shift, ShiftCorrection, StatutorySettlement, SupplierPayment, User
from app.core.errors import ApiError
from app.core.permissions import can_see_expected_cash, has_role, is_owner
from app.shared.services import D, build_excel_report, build_pdf_report, money_float, money_round
from app.modules.pos.shift_read_model import (
    person_name as _name, shift_figures as _figures,
    credit_down_payment, credit_return_cash_parts, is_split, refund_rails, return_cash_part, return_rails,
    refund_cash_out, returns_breakdown, split_cash_in, split_method_amounts,
)
from app.core import clock
from app.shared.print_format import document_date, document_datetime, document_digits, document_money


AR_METHODS = {"cash": "نقدي", "card": "بطاقة", "instapay": "إنستاباي", "credit": "آجل", "wallet": "محفظة", "insurance": "تأمين", "bank_transfer": "تحويل بنكي"}


def _refund_rails(sale: Sale) -> dict:
    """The rails a whole-invoice refund handed money back on (one definition, in shift_read_model)."""
    return refund_rails(sale)


def _return_rails(ret) -> dict:
    """The rails a partial or stand-alone return paid back on: the stored split, or the single refund method minus the
    part that was a company share or cancelled debt."""
    rails = return_rails(ret)
    if rails:
        return {m: D(v) for m, v in rails.items() if D(v) != 0}
    amount = D(ret.refund_amount) - D(ret.company_part or 0) - D(ret.debt_part or 0)
    return {(ret.refund_method or "cash"): amount} if amount > 0 else {}


def _day_bounds(day: date) -> tuple[datetime, datetime]:
    lo = datetime.combine(day, datetime.min.time())
    return lo, lo + timedelta(days=1)


def _drawers_at(covering_shifts: list, ts: Optional[datetime], bid: int) -> list:
    return [sh for sh in covering_shifts
            if sh.branch_id == bid and ts is not None and sh.opened_at <= ts <= (sh.closed_at or datetime.max)]


def _in_shift(covering_shifts: list, ts: Optional[datetime], bid: int) -> bool:
    return bool(_drawers_at(covering_shifts, ts, bid))


def _outside_drawers(covering_shifts: list, ts: Optional[datetime], bid: Optional[int], shift_id: Optional[int]) -> bool:
    """Cash out that no drawer counted: written outside every shift, or untagged while several drawers were open
    (see shift_read_model.untagged_cash_counts - such a row belongs to no drawer)."""
    if not _in_shift(covering_shifts, ts, bid):
        return True
    return shift_id is None and len(_drawers_at(covering_shifts, ts, bid)) != 1


def _supplier_outside(covering_shifts: list, payment) -> bool:
    """A cash supplier payment no drawer can own. It may be recorded without a drawer at all (a supplier is
    paid after the tills closed, or from office cash), so the day's recorded cash falls with nothing to count
    it - the same hole a cash expense had. A row from before the branch column existed (branch NULL) is
    charged to every drawer whose segment covers the moment, so it reaches a drawer whenever one was open."""
    if payment.branch_id is None:
        ts = payment.paid_at
        return not any(ts is not None and sh.opened_at <= ts <= (sh.closed_at or datetime.max) for sh in covering_shifts)
    return _outside_drawers(covering_shifts, payment.paid_at, payment.branch_id, payment.shift_id)


def _sales_side(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """The day's sales by tender rail, and the money handed back on it."""
    sq = db.query(Sale).filter(Sale.created_at >= lo, Sale.created_at < hi, Sale.status.in_(("completed", "refunded")))
    if branch_id:
        sq = sq.filter(Sale.branch_id == branch_id)
    sales = sq.options(selectinload(Sale.payments)).all()
    by_method: dict[str, Decimal] = {}
    for s in sales:
        if is_split(s):
            # each tender leg on its own rail (wallet fee and change handed back left out)
            for method, amt in split_method_amounts(s).items():
                by_method[method] = by_method.get(method, Decimal("0")) + amt
        else:
            by_method[s.payment_method] = by_method.get(s.payment_method, Decimal("0")) + D(s.total_amount)
    gross = sum(by_method.values(), Decimal("0"))

    # returns are counted on the day the money went back, which may differ from the invoice day
    ref_ids = [int(r[0]) for r in db.query(AuditLog.entity_id).filter(
        AuditLog.action == "SALE_REFUNDED", AuditLog.created_at >= lo, AuditLog.created_at < hi).all() if str(r[0]).isdigit()]
    refunded = []
    if ref_ids:
        rq = db.query(Sale).filter(Sale.id.in_(ref_ids))
        if branch_id:
            rq = rq.filter(Sale.branch_id == branch_id)
        refunded = rq.options(selectinload(Sale.payments)).all()
    # partial and stand-alone returns (return invoices) count on the day they were made
    retq = db.query(SaleReturn).filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    if branch_id:
        retq = retq.filter(SaleReturn.branch_id == branch_id)
    returns_rows = retq.all()
    # one definition of what the day gave back, shared with the shift slip and the profit and loss (#1543): the rails
    # the money went back on (cash included), the insurer's share reversed, and the debt cancelled. They add up.
    parts = returns_breakdown(db, returns_rows, refunded)
    refunds_total = parts["total"]
    refunds_cash = parts["cash"]
    refunds_insurance = parts["insurance"]
    refunds_debt_cancelled = parts["debt_cancelled"]
    refunds_by_method = dict(parts["by_method"])
    cash_sales = by_method.get("cash", Decimal("0")) + sum((credit_down_payment(s) for s in sales), Decimal("0"))
    # a pay-at-the-door delivery is not cash at the till; the driver's handover is what reaches a drawer
    cash_sales -= sum((D(s.total_amount) for s in sales if s.cash_at_door and not is_split(s)), Decimal("0"))
    return {
        "sales": sales, "by_method": by_method, "gross": gross, "refunded": refunded, "returns_rows": returns_rows,
        "refunds_total": refunds_total, "refunds_cash": refunds_cash, "refunds_by_method": refunds_by_method,
        "refunds_insurance": refunds_insurance, "refunds_debt_cancelled": refunds_debt_cancelled,
        "cash_sales": cash_sales,
    }

def _expenses_side(db: Session, day: date, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """The day's expenses and the supplier payments it made."""
    # The sheet's expense figures read the date the owner put on the expense, the same window the ledger and the profit
    # and loss read, so the day sheet and the P&L name the same day for the same expense. The cash, though, left the
    # drawer on the day the row was written, so the drawer figures and the day's recorded cash keep the written day and
    # the sheet states the difference (below) instead of dropping it.
    eq = db.query(Expense).filter(Expense.expense_date == day, Expense.category != "supplier_payment")
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    expenses = eq.all()
    expenses_total = sum((D(e.amount) for e in expenses), Decimal("0"))
    expenses_cash = sum((D(e.amount) for e in expenses if e.payment_method == "cash"), Decimal("0"))
    recq = db.query(Expense).filter(Expense.created_at >= lo, Expense.created_at < hi, Expense.category != "supplier_payment")
    if branch_id:
        recq = recq.filter(Expense.branch_id == branch_id)
    expenses_written = recq.all()
    # the same block the expense register prints, from the same function: one rule, two pages (#2146)
    from app.modules.finance.finance_service import written_elsewhere_block  # local import: finance is a leaf here
    elsewhere = written_elsewhere_block(expenses_written, day, day)
    written_elsewhere = elsewhere["rows"]
    written_elsewhere_total = elsewhere["total"]
    written_elsewhere_cash = elsewhere["cash"]
    expenses_written_cash = sum((D(e.amount) for e in expenses_written if e.payment_method == "cash"), Decimal("0"))
    spq = db.query(SupplierPayment).filter(SupplierPayment.paid_at >= lo, SupplierPayment.paid_at < hi)
    if branch_id:
        spq = spq.filter(or_(SupplierPayment.branch_id == branch_id, SupplierPayment.branch_id.is_(None)))
    sup = spq.all()
    supplier_total = sum((D(p.amount) for p in sup), Decimal("0"))
    supplier_cash = sum((D(p.amount) for p in sup if p.payment_method == "cash"), Decimal("0"))
    return {
        "expenses": expenses, "expenses_total": expenses_total, "expenses_cash": expenses_cash,
        # written on this day, whatever date the owner put on them: the cash side reads this set
        "expenses_written": expenses_written, "expenses_written_cash": expenses_written_cash,
        "written_elsewhere": written_elsewhere, "written_elsewhere_total": written_elsewhere_total,
        "written_elsewhere_cash": written_elsewhere_cash,
        "supplier_payments": sup, "supplier_total": supplier_total, "supplier_cash": supplier_cash,
    }


def _sale_cash(sale) -> Decimal:
    """The cash one sale put in a drawer: the split rail when the invoice was split, else the whole amount."""
    if is_split(sale):
        return split_cash_in(sale)
    return D(sale.total_amount) if sale.payment_method == "cash" else credit_down_payment(sale)


def _cash_after_day_end(db: Session, shift_ids: list, hi: datetime) -> Decimal:
    """Cash taken in this day's drawers after the day ended, i.e. after midnight.

    The drawer row stays on its opening day so a shift crossing midnight is not counted twice, which is right - but
    then that day's sheet shows an Expected larger than anything in its own sales block, with nothing saying why
    (#1709). This is the figure the sheet names."""
    if not shift_ids:
        return Decimal("0")
    rows = (db.query(Sale)
            .filter(Sale.shift_id.in_(shift_ids), Sale.created_at >= hi, Sale.status == "completed")
            .all())
    return sum((_sale_cash(s) for s in rows if not s.cash_at_door), Decimal("0"))


def _cash_in_prior_day_drawers(covering_shifts: list, sales: list, lo: datetime) -> Decimal:
    """Cash sales today that a drawer counted, where that drawer's row is on an earlier day's sheet.

    `_cash_outside_shifts` only names cash that is inside no shift at all. A sale after midnight is inside the shift
    that opened before it, so it was counted - by a drawer the earlier sheet prints. Without this line the day shows
    cash sales and no drawer cash and never says where the drawer is (#1709)."""
    total = Decimal("0")
    for s in sales:
        if s.cash_at_door or not (is_split(s) or s.payment_method in ("cash", "credit")):
            continue
        covering = _drawers_at(covering_shifts, s.created_at, s.branch_id)
        if covering and all(sh.opened_at < lo for sh in covering):
            total += _sale_cash(s)
    return total


def _drawer_side(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """The day's drawer rows, what the counted drawers add up to, and the corrections recorded on them."""
    shq = (
        db.query(Shift)
        .options(joinedload(Shift.branch), joinedload(Shift.opener), joinedload(Shift.closer))
        .filter(Shift.opened_at >= lo, Shift.opened_at < hi)
    )
    if branch_id:
        shq = shq.filter(Shift.branch_id == branch_id)
    shifts = shq.order_by(Shift.opened_at).all()
    rows, exp_sum, cnt_sum, var_sum, open_count = [], Decimal("0"), Decimal("0"), Decimal("0"), 0
    reopened_open = 0
    # a drawer counted and then opened again: the count and the variance stay on the row, but the day settles nothing
    # for it, so their totals are kept apart and the export prints them as counted-but-not-settled
    reopened_exp, reopened_cnt, reopened_diff = Decimal("0"), Decimal("0"), Decimal("0")
    for sh in shifts:
        closed = sh.status == "closed"
        # a drawer that was counted and then opened again: the figures it was counted at stay on the row, but the
        # day has no settled variance for it until it is closed again
        reopened = not closed and sh.reopened_at is not None
        expected = D(sh.expected_cash) if closed and sh.expected_cash is not None else D(_figures(db, sh)["expected_cash"])
        row = {
            "id": sh.id, "branch_id": sh.branch_id, "branch_name_en": sh.branch.name_en if sh.branch else "",
            "branch_name_ar": sh.branch.name_ar if sh.branch else "", "status": sh.status,
            "opened_at": sh.opened_at.isoformat() if sh.opened_at else None,
            "closed_at": sh.closed_at.isoformat() if sh.closed_at else None,
            "opened_by": _name(sh.opener), "closed_by": _name(sh.closer),
            "opening_cash": money_float(D(sh.opening_cash)), "expected_cash": money_float(expected),
            "counted_cash": None, "difference": None, "reason": sh.difference_reason or "",
            "reopened": reopened,
            "reopened_at": sh.reopened_at.isoformat() if sh.reopened_at else None,
        }
        if reopened:
            reopened_open += 1
            if sh.last_closed_counted_cash is not None:
                # it was counted before it was opened again: show that count and variance on the row, but keep them
                # out of the day's settled totals, which stay open until the drawer is closed again
                if sh.last_closed_expected_cash is not None:
                    row["expected_cash"] = money_float(D(sh.last_closed_expected_cash))
                    reopened_exp += D(sh.last_closed_expected_cash)
                row["counted_cash"] = money_float(D(sh.last_closed_counted_cash))
                row["difference"] = money_float(D(sh.last_closed_difference or 0))
                reopened_cnt += D(sh.last_closed_counted_cash)
                reopened_diff += D(sh.last_closed_difference or 0)
        if closed and sh.counted_cash is not None:
            counted = D(sh.counted_cash)
            diff = money_round(counted - expected)
            row["counted_cash"], row["difference"] = money_float(counted), money_float(diff)
            exp_sum += expected
            cnt_sum += counted
            var_sum += diff
        else:
            open_count += 1
        rows.append(row)

    # Coverage includes shifts opened before midnight. Keep the drawer-count
    # rows above on their opening day so a multi-day shift is not counted twice.
    coverage_q = db.query(Shift).filter(
        Shift.opened_at < hi,
        or_(Shift.closed_at.is_(None), Shift.closed_at >= lo),
    )
    if branch_id:
        coverage_q = coverage_q.filter(Shift.branch_id == branch_id)
    covering_shifts = coverage_q.all()

    # A correction explains a drawer difference without rewriting it: the day's variance stays exactly as the
    # closer counted it, and whatever the corrections on those shifts do not cover is what is still unexplained.
    corr_rows = (db.query(ShiftCorrection).filter(ShiftCorrection.shift_id.in_([sh.id for sh in shifts])).all()
                 if shifts else [])
    corr_by_shift: dict[int, dict] = {}
    corr_net = Decimal("0")
    for c in corr_rows:
        amt = D(c.adjustment_amount)
        corr_net += amt
        slot = corr_by_shift.setdefault(c.shift_id, {"shift_id": c.shift_id, "count": 0, "net_adjustment": Decimal("0")})
        slot["count"] += 1
        slot["net_adjustment"] += amt
    unexplained = money_round(var_sum - corr_net)
    later_cash = _cash_after_day_end(db, [sh.id for sh in shifts], hi)
    return {
        "shifts": shifts, "rows": rows, "expected_total": exp_sum, "counted_total": cnt_sum, "variance_total": var_sum,
        "later_cash": later_cash,
        "open_count": open_count, "reopened_open": reopened_open, "reopened_expected": reopened_exp,
        "reopened_counted": reopened_cnt, "reopened_difference": reopened_diff, "covering_shifts": covering_shifts,
        "corrections": corr_rows, "corrections_by_shift": corr_by_shift, "corrections_net": corr_net,
        "unexplained": unexplained,
    }


def _cash_outside_shifts(covering_shifts: list, sales: list, expenses_written: list, supplier_payments: list,
                         statutory_cash: Optional[list] = None) -> dict:
    """Cash the system recorded on this day that no drawer counted: it never reached a drawer count."""
    cash_sales_out = sum(((split_cash_in(s) if is_split(s) else D(s.total_amount) if s.payment_method == "cash" else credit_down_payment(s))
                          for s in sales if (is_split(s) or s.payment_method in ("cash", "credit")) and not s.cash_at_door
                          and not _in_shift(covering_shifts, s.created_at, s.branch_id)), Decimal("0"))
    # the cash that left a drawer today is the cash on the expenses written today, whatever date they carry
    cash_exp_out = sum((D(e.amount) for e in expenses_written
                        if e.payment_method == "cash" and _outside_drawers(covering_shifts, e.created_at, e.branch_id, e.shift_id)),
                       Decimal("0"))
    supplier_cash_out = sum((D(p.amount) for p in supplier_payments
                             if p.payment_method == "cash" and _supplier_outside(covering_shifts, p)), Decimal("0"))
    # a cash remittance to the authority that no drawer can own (written outside every shift, or untagged while two
    # drawers were open): the day's recorded cash falls by it with nothing to count it, the same hole as an expense
    statutory_cash_out = sum((D(s.amount) for s in (statutory_cash or [])
                              if _outside_drawers(covering_shifts, s.paid_at, s.branch_id, s.shift_id)), Decimal("0"))
    return {"cash_sales_out": cash_sales_out, "cash_exp_out": cash_exp_out, "supplier_cash_out": supplier_cash_out,
            "statutory_cash_out": statutory_cash_out}


def _statutory_side(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """Cash the day paid the insurance and tax authority: it leaves the drawer exactly as a cash expense does."""
    sq = db.query(StatutorySettlement).filter(
        StatutorySettlement.paid_at >= lo, StatutorySettlement.paid_at < hi,
        StatutorySettlement.payment_method == "cash")
    if branch_id:
        sq = sq.filter(StatutorySettlement.branch_id == branch_id)
    rows = sq.all()
    return {"cash_rows": rows, "cash_total": sum((D(s.amount) for s in rows), Decimal("0"))}


def _collections_side(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """Debt collections, driver remittances, cash still with the drivers, and company claim settlements."""
    dcq = db.query(CustomerPayment).filter(CustomerPayment.created_at >= lo, CustomerPayment.created_at < hi)
    if branch_id:
        dcq = dcq.filter(CustomerPayment.branch_id == branch_id)
    debt_rows = dcq.all()
    debt_total = sum((D(p.amount) for p in debt_rows), Decimal("0"))
    debt_cash = sum((D(p.amount) for p in debt_rows if p.method == "cash"), Decimal("0"))
    rmq = db.query(DeliveryRemittance).filter(DeliveryRemittance.created_at >= lo, DeliveryRemittance.created_at < hi)
    if branch_id:
        rmq = rmq.filter(DeliveryRemittance.branch_id == branch_id)
    remit_cash = sum((D(r.amount) for r in rmq.all()), Decimal("0"))
    # cash still with the drivers when the day ended: a pay-at-the-door order delivered by then, what the driver brought
    # back minus what he had handed into a drawer by then. It is not drawer cash, so it is not in net_cash_recorded.
    doorq = db.query(Sale).filter(Sale.cash_at_door == True, Sale.delivery_status == "delivered",  # noqa: E712
                                  Sale.delivered_at < hi)
    if branch_id:
        doorq = doorq.filter(Sale.branch_id == branch_id)
    door_sales = doorq.all()
    handed = {}
    if door_sales:
        handed = {sid: D(total or 0) for sid, total in db.query(DeliveryRemittance.sale_id, func.sum(DeliveryRemittance.amount)).filter(
            DeliveryRemittance.sale_id.in_([s.id for s in door_sales]), DeliveryRemittance.created_at < hi).group_by(DeliveryRemittance.sale_id).all()}
    cash_with_drivers = sum((max(Decimal("0"), D(s.delivery_collected or 0) - handed.get(s.id, Decimal("0"))) for s in door_sales), Decimal("0"))
    # cash a company paid for its claims into a drawer today: the shift's expected cash counts it, so the day's
    # recorded drawer cash has to count it too. Cash that went to the safe (no drawer) is not drawer cash.
    csq = db.query(ClaimSettlement).filter(ClaimSettlement.created_at >= lo, ClaimSettlement.created_at < hi,
                                           ClaimSettlement.method == "cash")
    if branch_id:
        csq = csq.filter(ClaimSettlement.branch_id == branch_id)
    settle_rows = csq.all()
    settle_total = sum((D(s.amount) for s in settle_rows), Decimal("0"))
    settle_cash = sum((D(s.amount) for s in settle_rows if s.shift_id is not None), Decimal("0"))
    return {
        "debt_rows": debt_rows, "debt_total": debt_total, "debt_cash": debt_cash, "remit_cash": remit_cash,
        "cash_with_drivers": cash_with_drivers, "settle_rows": settle_rows, "settle_total": settle_total,
        "settle_cash": settle_cash,
    }


def build_closing(db: Session, day: date, branch_id: Optional[int]) -> dict:
    lo, hi = _day_bounds(day)
    money_in = _sales_side(db, lo, hi, branch_id)
    money_out = _expenses_side(db, day, lo, hi, branch_id)
    drawers = _drawer_side(db, lo, hi, branch_id)
    statutory = _statutory_side(db, lo, hi, branch_id)
    outside = _cash_outside_shifts(drawers["covering_shifts"], money_in["sales"], money_out["expenses_written"],
                                   money_out["supplier_payments"], statutory["cash_rows"])
    prior_drawer_cash = _cash_in_prior_day_drawers(drawers["covering_shifts"], money_in["sales"], lo)
    collected = _collections_side(db, lo, hi, branch_id)

    # the cash side reads the day the money moved, so a backdated expense still counts against today's drawer; and a
    # cash remittance to the authority left the drawer today, so the day's recorded cash falls by it as a cash expense
    # does, while a bank remittance never touched a drawer and is not here
    net_cash_recorded = (money_in["cash_sales"] + collected["debt_cash"] + collected["remit_cash"] + collected["settle_cash"]
                         - money_in["refunds_cash"] - money_out["expenses_written_cash"] - money_out["supplier_cash"]
                         - statutory["cash_total"])
    return {
        "day": day.isoformat(),
        "branch_id": branch_id,
        "sales": {
            "invoices": len(money_in["sales"]), "gross": money_float(money_in["gross"]),
            "by_method": [{"method": k, "amount": money_float(v)} for k, v in sorted(money_in["by_method"].items())],
        },
        "returns": {"count": len(money_in["refunded"]) + len(money_in["returns_rows"]), "total": money_float(money_in["refunds_total"]),
                    "cash": money_float(money_in["refunds_cash"]),
                    # the two parts of a return that never were drawer money, stated so the block adds up to the total
                    "insurance": money_float(money_in["refunds_insurance"]),
                    "debt_cancelled": money_float(money_in["refunds_debt_cancelled"]),
                    "by_method": [{"method": k, "amount": money_float(v)} for k, v in sorted(money_in["refunds_by_method"].items())]},
        "expenses": {"count": len(money_out["expenses"]), "total": money_float(money_out["expenses_total"]),
                     "cash": money_float(money_out["expenses_cash"]),
                     # the books' basis: the date on the expense, the same one the ledger and the profit and loss read
                     "basis": "expense_date",
                     # written on this day but dated another one: its cash left this day's drawer, so it is stated here
                     # rather than silently counted on the day it does not belong to
                     "written_here_dated_elsewhere": {"count": len(money_out["written_elsewhere"]),
                                                      "total": money_float(money_out["written_elsewhere_total"]),
                                                      "cash": money_float(money_out["written_elsewhere_cash"])},
                     "supplier_payments_total": money_float(money_out["supplier_total"]),
                     "supplier_payments_cash": money_float(money_out["supplier_cash"])},
        "debt_collections": {"count": len(collected["debt_rows"]), "total": money_float(collected["debt_total"]),
                             "cash": money_float(collected["debt_cash"])},
        # cash paid to the insurance and tax authority out of a till: it is a cash-out of the day, not an expense
        "statutory_settlements": {"count": len(statutory["cash_rows"]),
                                  "cash": money_float(statutory["cash_total"])},
        "claim_settlements": {"count": len(collected["settle_rows"]), "total": money_float(collected["settle_total"]),
                              "cash_into_drawer": money_float(collected["settle_cash"])},
        "net_sales": money_float(money_in["gross"] - money_in["refunds_total"]),
        "shifts": drawers["rows"],
        "reconciliation": {
            "closed_shifts": len(drawers["rows"]) - drawers["open_count"], "open_shifts": drawers["open_count"],
            # open again after being counted: the day cannot read settled while one of these is open
            "reopened_open_count": drawers["reopened_open"],
            # counted, then opened again: real money in a drawer the day does not settle until it is closed again
            "reopened_expected_cash": money_float(drawers["reopened_expected"]),
            "reopened_counted_cash": money_float(drawers["reopened_counted"]),
            "reopened_difference": money_float(drawers["reopened_difference"]),
            "expected_cash": money_float(drawers["expected_total"]), "counted_cash": money_float(drawers["counted_total"]),
            "variance": money_float(drawers["variance_total"]),
            "corrections": {
                "count": len(drawers["corrections"]),
                "net_adjustment": money_float(drawers["corrections_net"]),
                "shifts": [{"shift_id": k, "count": v["count"], "net_adjustment": money_float(v["net_adjustment"])}
                           for k, v in sorted(drawers["corrections_by_shift"].items())],
            },
            "unexplained_variance": money_float(drawers["unexplained"]),
            "net_cash_recorded": money_float(net_cash_recorded),
            "cash_delivery_remittances": money_float(collected["remit_cash"]),
            "cash_with_drivers": money_float(collected["cash_with_drivers"]),
            "cash_debt_collections": money_float(collected["debt_cash"]),
            "claim_settlements_cash": money_float(collected["settle_cash"]),
            "cash_sales_outside_shifts": money_float(outside["cash_sales_out"]),
            # the same cash, seen from the other side of midnight: this day's drawers hold cash taken after the day
            # ended (named on this sheet), and today's cash sales sit in a drawer an earlier sheet prints (#1709)
            "drawer_cash_after_day_end": money_float(drawers["later_cash"]),
            "cash_sales_in_prior_day_drawers": money_float(prior_drawer_cash),
            "cash_expenses_outside_shifts": money_float(outside["cash_exp_out"]),
            "cash_supplier_payments_outside_shifts": money_float(outside["supplier_cash_out"]),
            # cash paid to the authority that no drawer could own: it lowers the day like an expense written outside
            # every shift, so it names itself here and it unbalances the day the same way
            "cash_statutory_settlements_outside_shifts": money_float(outside["statutory_cash_out"]),
            # a day balances when every drawer was counted, nothing was recorded outside a shift, and the variance
            # the shifts left behind is fully explained by the corrections recorded on them
            "balanced": (drawers["open_count"] == 0 and drawers["reopened_open"] == 0
                         and abs(drawers["unexplained"]) < Decimal("0.005") and outside["cash_sales_out"] == 0
                         and outside["cash_exp_out"] == 0 and outside["supplier_cash_out"] == 0
                         and outside["statutory_cash_out"] == 0 and bool(drawers["rows"])),
        },
    }


def closing_export_rows(d: dict, ar: bool, paper: bool = False) -> list[list[str]]:
    """The exported day sheet's rows (the PDF/xlsx export and the tests share them). Every cash path the closing counts
    gets a line, and the sheet ends with the day's recorded cash, so the owner can add the sheet up to that figure.
    paper=True is the PDF: paper prints Arabic-Indic money, while the xlsx keeps numeric cells with the Latin point."""
    t = (lambda en, a: a if ar else en)
    m = (lambda x: document_money(x, "ar" if ar else "en")) if paper else (lambda x: f"{x:.2f}")  # noqa: E731
    # the count and note column prints its own figures too: no Latin 5 beside ١٬٥٥٣٫١٥
    digit = (lambda text: document_digits(text, "ar" if ar else "en")) if paper else (lambda text: text)  # noqa: E731
    pm = lambda k: AR_METHODS.get(k, k) if ar else k  # noqa: E731
    rows: list[list[str]] = [[t("Sales (gross)", "المبيعات (قبل المرتجعات)"), m(d["sales"]["gross"]), str(d["sales"]["invoices"])]]
    rows += [[f"  {pm(x['method'])}", m(x["amount"]), ""] for x in d["sales"]["by_method"]]
    rows += [
        [t("Returns", "المرتجعات"), m(d["returns"]["total"]), str(d["returns"]["count"])],
    ]
    rows += [[f"  {pm(x['method'])}", m(x["amount"]), ""] for x in d["returns"].get("by_method", [])]
    if d["returns"].get("insurance"):
        rows.append([t("  of which the insurer's share reversed", "  منها حصة التأمين المرتجعة"), m(d["returns"]["insurance"]), ""])
    if d["returns"].get("debt_cancelled"):
        rows.append([t("  of which debt cancelled", "  منها ديون اتلغت"), m(d["returns"]["debt_cancelled"]), ""])
    rows += [
        [t("Net sales", "صافي المبيعات"), m(d["net_sales"]), ""],
        [t("Expenses", "المصروفات"), m(d["expenses"]["total"]), str(d["expenses"]["count"])],
    ]
    elsewhere = d["expenses"].get("written_here_dated_elsewhere") or {}
    if elsewhere.get("count"):
        # the sheet must not drop an expense whose cash left today but whose date is another day: it is named here
        rows.append([t("  of which written today, dated another day", "  منها اتسجل النهاردة بتاريخ يوم تاني"),
                     m(elsewhere["total"]), str(elsewhere["count"])])
    rows += [
        [t("Supplier payments", "دفعات الموردين"), m(d["expenses"]["supplier_payments_total"]), ""],
        # cash out to the insurance and tax authority: a cash-out of the day like an expense, so the sheet names it
        [t("Cash paid to the insurance and tax authority", "كاش مدفوع للتأمينات والضرائب"),
         m(d.get("statutory_settlements", {}).get("cash", 0)), str(d.get("statutory_settlements", {}).get("count", 0))],
    ]
    for sh in d["shifts"]:
        who = (sh["closed_by"]["ar"] or sh["closed_by"]["en"]) if ar else sh["closed_by"]["en"]
        name = (sh["branch_name_ar"] or sh["branch_name_en"]) if ar else sh["branch_name_en"]
        if sh["counted_cash"] is not None:
            # the count decides the line, not the status: a drawer counted and then opened again still has a count
            # and a variance, and the sheet that leaves the building must show them
            line = (f"{t('Shift', 'شيفت')} #{sh['id']} {name}: {t('expected', 'المتوقع')} {m(sh['expected_cash'])}"
                    f" / {t('counted', 'المعدود')} {m(sh['counted_cash'])}")
            if who:
                line += f" / {t('closed by', 'قفل بواسطة')} {who}"
            if sh.get("reopened"):
                # counted, then opened again: the day settles no variance for this drawer, so its difference stays out
                # of the amount column (where it would not add up to the Variance line) and is stated in the note
                line += f" / {t('open again', 'مفتوح تاني')}"
                note = sh["reason"]
                if sh["difference"] is not None:
                    note = "; ".join(x for x in (note, f"{t('counted but not settled', 'معدود بس مش محسوب')} {m(sh['difference'])}") if x)
                rows.append([line, "", note])
                continue
            rows.append([line, m(sh["difference"]), sh["reason"]])
        else:
            rows.append([f"{t('Shift', 'شيفت')} #{sh['id']} {name}: {t('still open', 'لسه مفتوح')}", "", ""])
    r = d["reconciliation"]
    rows += [
        [t("Expected drawer cash (closed shifts)", "المتوقع في الدرج (الشيفتات المقفولة)"), m(r["expected_cash"]), ""],
        [t("Counted drawer cash", "المعدود في الدرج"), m(r["counted_cash"]), ""],
        [t("Variance", "الفرق"), m(r["variance"]), ""],
        [t("Counted but not settled (drawer open again)", "معدود بس مش محسوب (درج مفتوح تاني)"),
         m(r.get("reopened_difference", 0)), str(r.get("reopened_open_count", 0))],
        [t("Drawer corrections recorded", "تصحيحات مسجلة على الشيفتات"), m(r["corrections"]["net_adjustment"]), str(r["corrections"]["count"])],
        [t("Still unexplained", "لسه مش مفسر"), m(r["unexplained_variance"]), ""],
        [t("Cash sales outside any shift", "مبيعات كاش خارج أي شيفت"), m(r["cash_sales_outside_shifts"]), ""],
        [t("of the drawers above, cash taken after midnight", "من الدرج اللي فوق: كاش اتاخد بعد نص الليل"),
         m(r.get("drawer_cash_after_day_end", 0)), ""],
        [t("Cash sales counted in a drawer opened on an earlier day", "مبيعات كاش اتحسبت في درج اتفتح يوم فات"),
         m(r.get("cash_sales_in_prior_day_drawers", 0)), ""],
        [t("Cash expenses outside any shift", "مصروفات كاش خارج أي شيفت"), m(r["cash_expenses_outside_shifts"]), ""],
        [t("Cash paid to suppliers outside any shift", "مدفوعات موردين كاش خارج أي شيفت"),
         m(r.get("cash_supplier_payments_outside_shifts", 0)), ""],
        [t("Cash remittances to the authority outside any shift", "توريدات كاش للتأمينات والضرائب خارج أي شيفت"),
         m(r.get("cash_statutory_settlements_outside_shifts", 0)), ""],
        [t("Company cash paid into a drawer", "كاش شركات دخل الدرج"), m(r.get("claim_settlements_cash", 0)), str(d.get("claim_settlements", {}).get("count", 0))],
    ]
    r = d["reconciliation"]
    rows += [
        [t("Cash debt collected", "تحصيل ديون كاش"), m(r.get("cash_debt_collections", 0)), str(d.get("debt_collections", {}).get("count", 0))],
        [t("Cash delivery remittances", "تحصيلات التوصيل كاش"), m(r.get("cash_delivery_remittances", 0)), ""],
        [t("Cash still with delivery drivers", "كاش لسه مع المناديب"), m(r.get("cash_with_drivers", 0)), ""],
        [t("Cash recorded for the day", "الكاش المسجل لليوم"), m(r.get("net_cash_recorded", 0)), ""],
    ]
    if paper:
        # the labels carry figures of their own (a shift's expected and counted cash) and the last column counts rows
        # of invoices: on paper they read in the same digits as the amount column, or the sheet looks two products
        rows = [[digit(row[0]), row[1], digit(row[2]) if len(row) > 2 else ""] for row in rows]
    return rows


def _require_report_access(user: User) -> None:
    """The owner, or a shift manager the owner granted the expected-cash capability (the person who reconciles the
    day). The grant alone is not enough: handed to an assistant it would open every drawer's variance."""
    if is_owner(user):
        return
    if has_role(user, "shift_manager", "pharmacist") and can_see_expected_cash(user):
        return
    raise ApiError(403, "report_owner_only",
                   "Only the owner, or a shift manager with the expected-cash permission, can see this report.")



def _branch(db: Session, branch_id: Optional[int]) -> Optional[int]:
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")
    return branch_id



def closing_page(db: Session, day: Optional[date], branch_id: Optional[int], current_user: User) -> dict:
    _require_report_access(current_user)
    return build_closing(db, day or clock.today(), _branch(db, branch_id))



def closing_export(day: Optional[date], branch_id: Optional[int], fmt: str, lang: str, db: Session, current_user: User) -> Response:
    _require_report_access(current_user)
    d = build_closing(db, day or clock.today(), _branch(db, branch_id))
    ar = lang == "ar"
    t = (lambda en, a: a if ar else en)
    rows = closing_export_rows(d, ar, paper=(fmt == "pdf"))
    headers = [t("Item", "البند"), t("Amount (EGP)", "المبلغ (ج.م)"), t("Count / note", "العدد / ملاحظة")]
    # the same shape every printed document uses: ٠٦/١٢/٢٠٢٦ ٢١:٥٤ in Arabic, never ISO inside Arabic text
    stamp = document_datetime(clock.now(), lang)
    day_text = document_date(d["day"], lang)
    title = f"فارما كور: الإغلاق اليومي {day_text}" if ar else f"PharmaCore Daily Closing {d['day']}"
    subtitle = (f"تاريخ الإصدار: {stamp} | أصدره: {current_user.full_name_ar or current_user.full_name_en}" if ar
                else f"Generated on {stamp} | by {current_user.full_name_en}")
    if fmt == "pdf":
        return Response(content=build_pdf_report(title, subtitle, headers, rows, lang=lang), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=pharmacore_daily_closing_{d['day']}.pdf"})
    data = build_excel_report("الإغلاق اليومي" if ar else "daily_closing", headers, rows, lang=lang, money_cols=[1], text_cols=[0])
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_daily_closing_{d['day']}.xlsx"})

