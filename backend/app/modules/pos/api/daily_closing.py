"""Daily closing: one page for the owner with the day's sales, returns, expenses, the drawer counts of every shift
and a reconciliation of the counted cash against what the system recorded.

Owner only: the expected drawer amount and the variances are exactly what the blind close hides from everyone else.
All money is Decimal; floats appear only in the JSON output."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.errors import ApiError
from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import AuditLog, Branch, ClaimSettlement, CustomerPayment, DeliveryRemittance, Expense, Sale, SaleReturn, Shift, ShiftCorrection, SupplierPayment, User
from app.core.permissions import can_see_expected_cash
from app.core.security import get_current_user
from app.shared.services import D, build_excel_report, build_pdf_report, money_float, money_round
from app.modules.pos.shift_read_model import (
    person_name as _name, shift_figures as _figures,
    credit_down_payment, credit_return_cash_parts, is_split, return_cash_part, return_rails, refund_cash_out, split_cash_in,
    split_method_amounts,
)
from app.core import clock

router = APIRouter()

AR_METHODS = {"cash": "نقدي", "card": "بطاقة", "instapay": "إنستاباي", "credit": "آجل", "wallet": "محفظة", "insurance": "تأمين", "bank_transfer": "تحويل بنكي"}


def _refund_rails(sale: Sale) -> dict:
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


def build_closing(db: Session, day: date, branch_id: Optional[int]) -> dict:
    lo, hi = _day_bounds(day)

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
    refunds_total = sum((D(s.total_amount) for s in refunded), Decimal("0"))
    refunds_cash = sum((refund_cash_out(s) for s in refunded), Decimal("0"))
    # partial and stand-alone returns (return invoices) count on the day they were made
    retq = db.query(SaleReturn).filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    if branch_id:
        retq = retq.filter(SaleReturn.branch_id == branch_id)
    returns_rows = retq.all()
    refunds_total += sum((D(r.refund_amount) for r in returns_rows), Decimal("0"))
    refunds_cash += sum((return_cash_part(r) for r in returns_rows), Decimal("0"))
    refunds_cash += sum(credit_return_cash_parts(db, returns_rows).values(), Decimal("0"))
    # the rail each refund went back on: cash is already the drawer figure above (it includes the cash part of a credit
    # return paid later), so only the card, wallet and instapay rails are added here
    refunds_by_method = {"cash": refunds_cash}
    for s in refunded:
        for method, amount in _refund_rails(s).items():
            if method != "cash" and amount != 0:
                refunds_by_method[method] = refunds_by_method.get(method, Decimal("0")) + amount
    for ret in returns_rows:
        for method, amount in _return_rails(ret).items():
            if method != "cash" and amount != 0:
                refunds_by_method[method] = refunds_by_method.get(method, Decimal("0")) + amount
    refunds_by_method = {k: v for k, v in refunds_by_method.items() if v != 0}
    cash_sales = by_method.get("cash", Decimal("0")) + sum((credit_down_payment(s) for s in sales), Decimal("0"))
    # a pay-at-the-door delivery is not cash at the till; the driver's handover is what reaches a drawer
    cash_sales -= sum((D(s.total_amount) for s in sales if s.cash_at_door and not is_split(s)), Decimal("0"))

    eq = db.query(Expense).filter(Expense.created_at >= lo, Expense.created_at < hi, Expense.category != "supplier_payment")
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    expenses = eq.all()
    expenses_total = sum((D(e.amount) for e in expenses), Decimal("0"))
    expenses_cash = sum((D(e.amount) for e in expenses if e.payment_method == "cash"), Decimal("0"))
    spq = db.query(SupplierPayment).filter(SupplierPayment.paid_at >= lo, SupplierPayment.paid_at < hi)
    if branch_id:
        spq = spq.filter(or_(SupplierPayment.branch_id == branch_id, SupplierPayment.branch_id.is_(None)))
    sup = spq.all()
    supplier_total = sum((D(p.amount) for p in sup), Decimal("0"))
    supplier_cash = sum((D(p.amount) for p in sup if p.payment_method == "cash"), Decimal("0"))

    shq = (
        db.query(Shift)
        .options(joinedload(Shift.branch), joinedload(Shift.opener), joinedload(Shift.closer))
        .filter(Shift.opened_at >= lo, Shift.opened_at < hi)
    )
    if branch_id:
        shq = shq.filter(Shift.branch_id == branch_id)
    shifts = shq.order_by(Shift.opened_at).all()
    rows, exp_sum, cnt_sum, var_sum, open_count = [], Decimal("0"), Decimal("0"), Decimal("0"), 0
    for sh in shifts:
        closed = sh.status == "closed"
        expected = D(sh.expected_cash) if closed and sh.expected_cash is not None else D(_figures(db, sh)["expected_cash"])
        row = {
            "id": sh.id, "branch_id": sh.branch_id, "branch_name_en": sh.branch.name_en if sh.branch else "",
            "branch_name_ar": sh.branch.name_ar if sh.branch else "", "status": sh.status,
            "opened_at": sh.opened_at.isoformat() if sh.opened_at else None,
            "closed_at": sh.closed_at.isoformat() if sh.closed_at else None,
            "opened_by": _name(sh.opener), "closed_by": _name(sh.closer),
            "opening_cash": money_float(D(sh.opening_cash)), "expected_cash": money_float(expected),
            "counted_cash": None, "difference": None, "reason": sh.difference_reason or "",
        }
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

    # cash that the system recorded on this day but outside every shift window never reached a drawer count
    def drawers_at(ts: Optional[datetime], bid: int) -> list:
        return [sh for sh in covering_shifts
                if sh.branch_id == bid and ts is not None and sh.opened_at <= ts <= (sh.closed_at or datetime.max)]

    def in_shift(ts: Optional[datetime], bid: int) -> bool:
        return bool(drawers_at(ts, bid))

    def outside_drawers(ts: Optional[datetime], bid: Optional[int], shift_id: Optional[int]) -> bool:
        """Cash out that no drawer counted: written outside every shift, or untagged while several drawers were open
        (see shift_read_model.untagged_cash_counts - such a row belongs to no drawer)."""
        if not in_shift(ts, bid):
            return True
        return shift_id is None and len(drawers_at(ts, bid)) != 1

    cash_sales_out = sum(((split_cash_in(s) if is_split(s) else D(s.total_amount) if s.payment_method == "cash" else credit_down_payment(s))
                          for s in sales if (is_split(s) or s.payment_method in ("cash", "credit")) and not s.cash_at_door
                          and not in_shift(s.created_at, s.branch_id)), Decimal("0"))
    cash_exp_out = sum((D(e.amount) for e in expenses
                        if e.payment_method == "cash" and outside_drawers(e.created_at, e.branch_id, e.shift_id)),
                       Decimal("0"))

    def supplier_outside(p) -> bool:
        """A cash supplier payment no drawer can own. It may be recorded without a drawer at all (a supplier is
        paid after the tills closed, or from office cash), so the day's recorded cash falls with nothing to count
        it - the same hole a cash expense had. A row from before the branch column existed (branch NULL) is
        charged to every drawer whose segment covers the moment, so it reaches a drawer whenever one was open."""
        if p.branch_id is None:
            ts = p.paid_at
            return not any(ts is not None and sh.opened_at <= ts <= (sh.closed_at or datetime.max) for sh in covering_shifts)
        return outside_drawers(p.paid_at, p.branch_id, p.shift_id)
    supplier_cash_out = sum((D(p.amount) for p in sup if p.payment_method == "cash" and supplier_outside(p)), Decimal("0"))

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
    # cash a company paid for its claims into a drawer today: the shift's expected cash counts it, so the day's
    # recorded drawer cash has to count it too. Cash that went to the safe (no drawer) is not drawer cash.
    csq = db.query(ClaimSettlement).filter(ClaimSettlement.created_at >= lo, ClaimSettlement.created_at < hi,
                                           ClaimSettlement.method == "cash")
    if branch_id:
        csq = csq.filter(ClaimSettlement.branch_id == branch_id)
    settle_rows = csq.all()
    settle_total = sum((D(s.amount) for s in settle_rows), Decimal("0"))
    settle_cash = sum((D(s.amount) for s in settle_rows if s.shift_id is not None), Decimal("0"))
    net_cash_recorded = cash_sales + debt_cash + remit_cash + settle_cash - refunds_cash - expenses_cash - supplier_cash
    return {
        "day": day.isoformat(),
        "branch_id": branch_id,
        "sales": {
            "invoices": len(sales), "gross": money_float(gross),
            "by_method": [{"method": k, "amount": money_float(v)} for k, v in sorted(by_method.items())],
        },
        "returns": {"count": len(refunded) + len(returns_rows), "total": money_float(refunds_total), "cash": money_float(refunds_cash),
                    "by_method": [{"method": k, "amount": money_float(v)} for k, v in sorted(refunds_by_method.items())]},
        "expenses": {"count": len(expenses), "total": money_float(expenses_total), "cash": money_float(expenses_cash),
                     "supplier_payments_total": money_float(supplier_total), "supplier_payments_cash": money_float(supplier_cash)},
        "debt_collections": {"count": len(debt_rows), "total": money_float(debt_total), "cash": money_float(debt_cash)},
        "claim_settlements": {"count": len(settle_rows), "total": money_float(settle_total), "cash_into_drawer": money_float(settle_cash)},
        "net_sales": money_float(gross - refunds_total),
        "shifts": rows,
        "reconciliation": {
            "closed_shifts": len(rows) - open_count, "open_shifts": open_count,
            "expected_cash": money_float(exp_sum), "counted_cash": money_float(cnt_sum), "variance": money_float(var_sum),
            "corrections": {
                "count": len(corr_rows),
                "net_adjustment": money_float(corr_net),
                "shifts": [{"shift_id": k, "count": v["count"], "net_adjustment": money_float(v["net_adjustment"])}
                           for k, v in sorted(corr_by_shift.items())],
            },
            "unexplained_variance": money_float(unexplained),
            "net_cash_recorded": money_float(net_cash_recorded),
            "cash_delivery_remittances": money_float(remit_cash),
            "cash_debt_collections": money_float(debt_cash),
            "claim_settlements_cash": money_float(settle_cash),
            "cash_sales_outside_shifts": money_float(cash_sales_out),
            "cash_expenses_outside_shifts": money_float(cash_exp_out),
            "cash_supplier_payments_outside_shifts": money_float(supplier_cash_out),
            # a day balances when every drawer was counted, nothing was recorded outside a shift, and the variance
            # the shifts left behind is fully explained by the corrections recorded on them
            "balanced": (open_count == 0 and abs(unexplained) < Decimal("0.005") and cash_sales_out == 0
                         and cash_exp_out == 0 and supplier_cash_out == 0 and bool(rows)),
        },
    }


def _owner(user: User) -> None:
    if not can_see_expected_cash(user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")


def _branch(db: Session, branch_id: Optional[int]) -> Optional[int]:
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")
    return branch_id


@router.get("/api/finance/daily-closing")
def daily_closing(
    day: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _owner(current_user)
    return build_closing(db, day or clock.today(), _branch(db, branch_id))


def closing_export_rows(d: dict, ar: bool) -> list[list[str]]:
    """The exported day sheet's rows (the PDF/xlsx export and the tests share them). Every cash path the closing counts
    gets a line, and the sheet ends with the day's recorded cash, so the owner can add the sheet up to that figure."""
    t = (lambda en, a: a if ar else en)
    m = lambda x: f"{x:.2f}"  # noqa: E731
    pm = lambda k: AR_METHODS.get(k, k) if ar else k  # noqa: E731
    rows: list[list[str]] = [[t("Sales (gross)", "المبيعات (قبل المرتجعات)"), m(d["sales"]["gross"]), str(d["sales"]["invoices"])]]
    rows += [[f"  {pm(x['method'])}", m(x["amount"]), ""] for x in d["sales"]["by_method"]]
    rows += [
        [t("Returns", "المرتجعات"), m(d["returns"]["total"]), str(d["returns"]["count"])],
    ]
    rows += [[f"  {pm(x['method'])}", m(x["amount"]), ""] for x in d["returns"].get("by_method", [])]
    rows += [
        [t("Net sales", "صافي المبيعات"), m(d["net_sales"]), ""],
        [t("Expenses", "المصروفات"), m(d["expenses"]["total"]), str(d["expenses"]["count"])],
        [t("Supplier payments", "دفعات الموردين"), m(d["expenses"]["supplier_payments_total"]), ""],
    ]
    for sh in d["shifts"]:
        who = (sh["closed_by"]["ar"] or sh["closed_by"]["en"]) if ar else sh["closed_by"]["en"]
        name = (sh["branch_name_ar"] or sh["branch_name_en"]) if ar else sh["branch_name_en"]
        if sh["status"] == "closed":
            rows.append([f"{t('Shift', 'شيفت')} #{sh['id']} {name}: {t('expected', 'المتوقع')} {m(sh['expected_cash'])} / {t('counted', 'المعدود')} {m(sh['counted_cash'])} / {t('closed by', 'قفل بواسطة')} {who}", m(sh["difference"]), sh["reason"]])
        else:
            rows.append([f"{t('Shift', 'شيفت')} #{sh['id']} {name}: {t('still open', 'لسه مفتوح')}", "", ""])
    r = d["reconciliation"]
    rows += [
        [t("Expected drawer cash (closed shifts)", "المتوقع في الدرج (الشيفتات المقفولة)"), m(r["expected_cash"]), ""],
        [t("Counted drawer cash", "المعدود في الدرج"), m(r["counted_cash"]), ""],
        [t("Variance", "الفرق"), m(r["variance"]), ""],
        [t("Drawer corrections recorded", "تصحيحات مسجلة على الشيفتات"), m(r["corrections"]["net_adjustment"]), str(r["corrections"]["count"])],
        [t("Still unexplained", "لسه مش مفسر"), m(r["unexplained_variance"]), ""],
        [t("Cash sales outside any shift", "مبيعات كاش خارج أي شيفت"), m(r["cash_sales_outside_shifts"]), ""],
        [t("Cash expenses outside any shift", "مصروفات كاش خارج أي شيفت"), m(r["cash_expenses_outside_shifts"]), ""],
        [t("Cash paid to suppliers outside any shift", "مدفوعات موردين كاش خارج أي شيفت"),
         m(r.get("cash_supplier_payments_outside_shifts", 0)), ""],
        [t("Company cash paid into a drawer", "كاش شركات دخل الدرج"), m(r.get("claim_settlements_cash", 0)), str(d.get("claim_settlements", {}).get("count", 0))],
    ]
    r = d["reconciliation"]
    rows += [
        [t("Cash debt collected", "تحصيل ديون كاش"), m(r.get("cash_debt_collections", 0)), str(d.get("debt_collections", {}).get("count", 0))],
        [t("Cash delivery remittances", "تحصيلات التوصيل كاش"), m(r.get("cash_delivery_remittances", 0)), ""],
        [t("Cash recorded for the day", "الكاش المسجل لليوم"), m(r.get("net_cash_recorded", 0)), ""],
    ]
    return rows


@router.get("/api/finance/daily-closing/export")
def daily_closing_export(
    day: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    _owner(current_user)
    d = build_closing(db, day or clock.today(), _branch(db, branch_id))
    ar = lang == "ar"
    t = (lambda en, a: a if ar else en)
    rows = closing_export_rows(d, ar)
    headers = [t("Item", "البند"), t("Amount (EGP)", "المبلغ (ج.م)"), t("Count / note", "العدد / ملاحظة")]
    stamp = clock.now().strftime("%Y-%m-%d %H:%M")
    title = f"فارما كور: الإغلاق اليومي {d['day']}" if ar else f"PharmaCore Daily Closing {d['day']}"
    subtitle = (f"تاريخ الإصدار: {stamp} | أصدره: {current_user.full_name_ar or current_user.full_name_en}" if ar
                else f"Generated on {stamp} | by {current_user.full_name_en}")
    if fmt == "pdf":
        return Response(content=build_pdf_report(title, subtitle, headers, rows, lang=lang), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=pharmacore_daily_closing_{d['day']}.pdf"})
    data = build_excel_report("الإغلاق اليومي" if ar else "daily_closing", headers, rows, lang=lang, money_cols=[1], text_cols=[0])
    return Response(content=data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_daily_closing_{d['day']}.xlsx"})
