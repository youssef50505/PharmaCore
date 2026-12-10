"""Profit and loss, VAT and product movement reports: the queries and figures behind the routes.

Both profit and loss and the movement report are read only: they never write and never touch the medicines data.
Money is Decimal; floats appear only in the output. Profit and loss follows the same accrual view as the finance
page: revenue of completed sales, minus the cost of goods sold when they were sold, minus operating expenses of
the month (supplier payments are not deducted twice)."""
import calendar
import json
import re
from datetime import date, datetime, timedelta
from typing import Optional

from fastapi import HTTPException
from fastapi.responses import Response
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, joinedload

from decimal import Decimal
from app.modules.analytics.report_export import pct_of
from app.modules.analytics.reports_figures import margin_pct
from app.modules.purchasing.purchases_service import po_tax_share
from app.core.monthcheck import check_year_month
from app.modules.finance.payroll_paid import (employer_insurance_parts, employer_insurance_total, paid_payroll,
                                                  withheld_parts, withheld_total)
from app.modules.finance import ledger as finance_ledger
from app.modules.finance.accounting import pct_change, sale_effects, totals
from app.core.errors import ApiError
from app.models import (AccountingPeriodClose, Expense, Medicine, MedicineBatch, PurchaseOrder, Sale, SaleItem,
                            SaleReturn, SaleReturnItem, Shift, ShiftHandover, SupplierCreditNote, User)
from app.core.permissions import can_see_profit, effective_roles
from app.shared.services import D, build_excel_report, build_pdf_report, money_float, money_round, tablets_per_box_expr
from app.shared.values import line_net_after_discount, refund_net_by_sale_item
from app.shared.refund_days import first_refund_subquery, not_settled_by_returns, refund_day
from app.core import clock
from app.modules.analytics.reports_service import check_branch
from app.modules.analytics.vat_book import TREATMENTS, vat_book
from app.modules.analytics.report_export import AR_EXPENSE_CATEGORY, EN_EXPENSE_CATEGORY
from app.shared.print_format import document_datetime, document_digits, document_money, document_month

EXPENSE_AR = AR_EXPENSE_CATEGORY
EXPENSE_EN = EN_EXPENSE_CATEGORY


def _month_bounds(month: Optional[str]) -> tuple[date, date, str]:
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ApiError(400, "month_invalid", "month must look like 2026-11")
        y, m = int(month[:4]), int(month[5:])
        try:
            check_year_month(y, m)
        except HTTPException:
            raise ApiError(400, "month_invalid", "month must look like 2026-11")
    else:
        t = clock.today()
        y, m = t.year, t.month
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), f"{y:04d}-{m:02d}"


def _owner(user: User) -> None:
    if not can_see_profit(user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")


def _pnl_numbers(db: Session, first: date, last: date, branch_id: Optional[int]) -> dict:
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    # aggregate in SQL instead of loading every sale row of the month
    t = totals(sale_effects(db, lo, hi, branch_id))
    eq = db.query(Expense.category, func.coalesce(func.sum(Expense.amount), 0.0)).filter(
        Expense.expense_date >= first, Expense.expense_date <= last
    )
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    invoices, revenue, cogs, tax = t["invoices"], t["revenue"], t["cogs"], t["tax"]
    refunded_count, refunded_total = t["refunded_count"], t["refund_total"] - t["refund_tax"]
    # Read the categories through the ledger's own naming, so a row typed as "سداد مورد" or "supplier-payment" lands
    # on the same line as "supplier_payment" instead of being counted as a cost the ledger never booked.
    by_cat: dict[str, Decimal] = {}
    for raw_cat, amt in eq.group_by(Expense.category).all():
        cat = finance_ledger.expense_category(raw_cat)
        if cat == finance_ledger.SUPPLIER_PAYMENT_CATEGORY:
            # money against a payable, not a cost of the month: the ledger books it to 2000 and the drawer leaves it
            # out, so counting it here would put the two reports back out of step by exactly the payment
            continue
        by_cat[cat] = by_cat.get(cat, Decimal("0")) + D(str(amt))
    salaries_net = by_cat.get("salaries", Decimal("0"))
    # A run's expense row is the net it paid out; the whole gross is the salary expense, because what the employee
    # never received (his insurance, his income tax, the advance installment deducted from him) was spent on his
    # behalf. The ledger books it the same way (finance/ledger.py), so both read the same gross for the month.
    withheld = withheld_total(withheld_parts(db, first, last, branch_id))
    by_cat["salaries"] = salaries_net + withheld
    # the employer's own insurance share is a cost of the month too: the ledger books it to 6150, so it belongs here
    employer = employer_insurance_total(employer_insurance_parts(db, first, last, branch_id))
    if employer:
        by_cat["employer_insurance"] = employer
    # stock lost by a manual adjustment or a stocktake: the ledger books it to 6900, so it is an expense of the month
    # here too, read from the same entries rather than counted a second time (#1561). Stock found on the shelf is a
    # negative loss and reduces the month's expenses, exactly as the ledger credits 6900.
    stock_loss = finance_ledger.stock_loss(db, first, last, branch_id)["net"]
    if stock_loss != Decimal("0"):
        by_cat["stock_loss"] = by_cat.get("stock_loss", Decimal("0")) + stock_loss
    gross = revenue - cogs
    variance = finance_ledger.drawer_variance(db, first, last, branch_id)
    # a drawer shortage is an expense of the month and an overage is income, exactly as the ledger books 6600, so the
    # expense list names it and the total carries it: closing a shift must not move the ledger without moving the P&L
    # (#1571). drawer_variance's net is signed as income (overage minus shortage), so the expense side is its negative,
    # the same way stock_loss above reads positive for a loss. The block below still splits it into shift and handover.
    if variance["net"] != Decimal("0"):
        by_cat["drawer_variance"] = by_cat.get("drawer_variance", Decimal("0")) - variance["net"]
    opex = sum(by_cat.values(), Decimal("0"))
    users = db.query(User).filter(User.is_active == True, or_(User.hire_date.is_(None), User.hire_date <= last))  # noqa: E712  (not hired yet: no payroll that month)
    if branch_id:
        users = users.filter(User.branch_id == branch_id)
    payroll_monthly = sum((D(u.salary or 0) for u in users.all()), Decimal("0"))
    # employees a payroll run already paid for this month are settled (see finance/payroll_paid.py)
    paid_rows, run_salaries = paid_payroll(db, first, last, branch_id)
    payroll_estimate = max(payroll_monthly - sum((sal for sal, _f, _l in paid_rows), Decimal("0")), Decimal("0"))
    # the estimate is compared with what was recorded as pay itself, not with the withheld liabilities on top of it
    payroll_unrecorded = max(payroll_estimate - max(salaries_net - run_salaries, Decimal("0")), Decimal("0"))
    return {
        "payroll_monthly": payroll_monthly, "payroll_unrecorded": payroll_unrecorded,
        # a drawer shortage is a cost of the month and an overage is income, exactly as the ledger books them
        "net_before_estimate": gross - opex,
        "drawer_variance": variance,
        "invoices": invoices, "revenue": revenue, "cogs": cogs, "gross": gross, "tax": tax,
        "opex_by_category": by_cat, "opex": opex, "net": gross - opex - payroll_unrecorded,
        "refunded_count": refunded_count, "refunded_total": refunded_total,
    }


def profit_loss(db: Session, month: Optional[str], branch_id: Optional[int], current_user: User) -> dict:
    _owner(current_user)
    check_branch(db, branch_id)
    first, last, label = _month_bounds(month)
    cur = _pnl_numbers(db, first, last, branch_id)
    pfirst = (first - timedelta(days=1)).replace(day=1)
    prev = _pnl_numbers(db, pfirst, first - timedelta(days=1), branch_id)

    payroll_monthly, payroll_unrecorded = cur["payroll_monthly"], cur["payroll_unrecorded"]

    def margin(profit: Decimal, revenue: Decimal) -> float:
        return margin_pct(profit, revenue)

    return {
        "month": label, "branch_id": branch_id, "date_from": first.isoformat(), "date_to": last.isoformat(),
        "invoices": cur["invoices"],
        "revenue": money_float(cur["revenue"]), "cogs": money_float(cur["cogs"]),
        "gross_profit": money_float(cur["gross"]), "gross_margin_pct": margin(cur["gross"], cur["revenue"]),
        "expenses": [{"category": k, "amount": money_float(v)} for k, v in sorted(cur["opex_by_category"].items(), key=lambda kv: kv[1], reverse=True)],
        "total_expenses": money_float(cur["opex"]), "net_profit": money_float(cur["net"]),
        # its own line, not folded into expenses: the owner sees which drawer moved the profit
        "drawer_variance": {
            "shift_shortage": money_float(cur["drawer_variance"]["shift_shortage"]),
            "shift_overage": money_float(cur["drawer_variance"]["shift_overage"]),
            "handover_shortage": money_float(cur["drawer_variance"]["handover_shortage"]),
            "handover_overage": money_float(cur["drawer_variance"]["handover_overage"]),
            "net": money_float(cur["drawer_variance"]["net"]),
        },
        "net_margin_pct": margin(cur["net"], cur["revenue"]),
        "info": {
            "refunded_count": cur["refunded_count"], "refunded_total": money_float(cur["refunded_total"]),
            "tax_collected": money_float(cur["tax"]), "refunds_total": money_float(cur["refunded_total"]),
            "payroll_monthly_estimate": money_float(payroll_monthly), "payroll_not_recorded": money_float(payroll_unrecorded),
            "payroll_estimated": payroll_unrecorded > 0, "payroll_estimate_deducted": money_float(payroll_unrecorded),
            "net_profit_before_estimated_payroll": money_float(cur["net_before_estimate"]),
        },
        "previous": {
            "month": f"{pfirst.year:04d}-{pfirst.month:02d}", "revenue": money_float(prev["revenue"]),
            "gross_profit": money_float(prev["gross"]), "net_profit": money_float(prev["net"]),
            "revenue_change_pct": pct_change(cur["revenue"], prev["revenue"]),
            "gross_profit_change_pct": pct_change(cur["gross"], prev["gross"]),
            "net_profit_change_pct": pct_change(cur["net"], prev["net"]),
        },
    }


NOT_FROZEN = "not_frozen_at_close"


def _closed_comparison(db: Session, month: str, branch_id: Optional[int], live_tax, live_input_vat,
                       live_net_payable) -> Optional[dict]:
    """The figures a closed month was closed with, beside what the same month computes to today (#1889).

    A close stores six figures on `AccountingPeriodClose.summary` and nothing else, so a rule fix that moves the
    month's tax leaves the filed return saying one thing and today's calculation another, with nobody able to see it.
    This compares the one figure both sides hold - the month's net output tax, frozen as `tax_net` - and says so
    plainly about the rest.

    What the close did not freeze is named, never blank and never zero: a difference printed as 0.00 for a figure
    nobody compared is a reassurance that is worse than no check at all (#1889). `None` is "cannot compare", and
    `reason` says why: `not_frozen_at_close` for a figure the close never stored, `branch_view` for a branch slice of
    a close that is shop-wide.
    """
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == month).first()
    if row is None:
        return None
    summary = json.loads(row.summary) if row.summary else {}
    frozen_tax = summary.get("tax_net")
    figures = []
    if frozen_tax is None:
        figures.append({"key": "output_vat", "frozen": None, "today": money_float(live_tax), "difference": None,
                        "comparable": False, "reason": NOT_FROZEN})
    elif branch_id:
        # the close froze the shop's month, not one branch's: subtracting a branch slice from it would invent a
        # difference that belongs to the other branch
        figures.append({"key": "output_vat", "frozen": money_float(frozen_tax), "today": money_float(live_tax),
                        "difference": None, "comparable": False, "reason": "branch_view"})
    else:
        figures.append({"key": "output_vat", "frozen": money_float(frozen_tax), "today": money_float(live_tax),
                        "difference": money_float(D(str(live_tax)) - D(str(frozen_tax))), "comparable": True,
                        "reason": None})
    # input VAT and the payable were never part of the freeze: both are compared against nothing, and the sheet says
    # so instead of printing the day's figure as if it had been filed (#1889, the #1878 case)
    figures.append({"key": "input_vat", "frozen": None, "today": live_input_vat, "difference": None,
                    "comparable": False, "reason": NOT_FROZEN})
    figures.append({"key": "net_vat_payable", "frozen": None, "today": live_net_payable, "difference": None,
                    "comparable": False, "reason": NOT_FROZEN})
    return {"month": month, "closed_on": row.closed_at.isoformat() if row.closed_at else None,
            "closed_by": row.closed_by, "figures": figures}


def _line_has_no_rate(item) -> bool:
    """A taxable line that was sold without a stored rate, and so carries no VAT in the base (#2160).

    One definition for the three places this figure is built from - the month's sales, its returns, and the
    whole-invoice refunds - so a line cannot be rate-less on one footing and rated on the next (#2445)."""
    return (getattr(item, "tax_treatment", None) or "shop") == "shop" and item.tax_rate_pct is None


def vat_report(db: Session, month: Optional[str], branch_id: Optional[int], current_user: User) -> dict:
    """Output VAT of a month for the tax return: taxable sales (net of tax), tax collected, tax given back on refunds
    (on the refund day, accounting.py) and the net tax due, with one row per day. Input VAT is the owner-entered tax on
    purchase orders received in the month (issue 242): `input_vat_recorded` says whether any was entered, `input_vat`
    is the total (booked like the ledger - the tax of the goods that arrived) and `net_vat_payable` nets it against
    the output. `net_tax_due` stays the output-only figure it always was, so existing consumers are unchanged.

    The taxable base is read from the invoice's lines by their own `tax_treatment`, not from the invoice total
    (#1915): `taxable_sales + exempt_sales + zero_rated_sales` is the month's net sales, and the taxable part is the
    only part that carries the collected tax. Refunds are split the same way, each one coming off the treatment it
    was sold under, so the three parts are the month's net base rather than its gross sales."""
    _owner(current_user)
    check_branch(db, branch_id)
    first, last, label = _month_bounds(month)
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    rows = sale_effects(db, lo, hi, branch_id, by_day=True)
    t = totals(rows)
    by_day: dict = {}
    for r in rows:
        by_day.setdefault(r["day"], []).append(r)
    # One VAT book for the shop (`vat_book`): the lines' own treatment, each line's net after its share of the invoice
    # discount, and every return taken off the bucket it came out of. The treatment book
    # (/api/reports/vat-by-treatment) reads the same function, so the two reports cannot print two different bases for
    # one month again (#1915, #1941, #1942). A bill that mixes a taxable medicine with an exempt one carries a single
    # tax figure for the whole invoice, so `total - tax` would call the exempt line taxable and report 200.00 of sales
    # against 14.00 of tax - 7% on a 14% sale.
    book = vat_book(db, lo, hi, branch_id)
    split = {t: Decimal("0") for t in TREATMENTS}
    # what came off each treatment, kept beside the net: the paper prints gross, the refunds, then net, and a reader
    # who only sees the net beside a refund total subtracts the refund a second time (#2267)
    refund_split = {t: Decimal("0") for t in TREATMENTS}
    days = []
    for d in sorted(by_day):
        dt = totals(by_day[d])
        found = book["sales"].get(d.isoformat(), {})
        sold = {k: found.get(k, Decimal("0")) for k in split}
        # A sale with no line rows at all - written before the lines were stored, or imported - carries no treatment
        # to read. Its net is counted as taxable, and that is an assumption in the treasury's favour, not a real
        # classification: an exemption the rows do not prove must not be claimed on a return, and the three parts
        # still have to cover the day's net sales.
        unaccounted = (dt["sales_total"] - dt["sales_tax"]) - sum(sold.values(), Decimal("0"))
        if unaccounted > 0:
            sold["shop"] += unaccounted
        back = book["refunds"].get(d.isoformat(), {})
        part = {k: sold[k] - back.get(k, Decimal("0")) for k in split}
        # A refund the ledger counts but no return row explains - a sale marked refunded without a return, or one
        # recorded by a stock movement alone - has no lines to read a treatment from. It comes off the taxable part,
        # the way every refund did before the split, and the day still nets to the ledger's own refund figure.
        unexplained = (dt["refund_total"] - dt["refund_tax"]) - sum(back.values(), Decimal("0"))
        if unexplained:
            part["shop"] -= unexplained
        for k, v in part.items():
            split[k] += v
        for k in split:
            refund_split[k] += back.get(k, Decimal("0"))
        refund_split["shop"] += unexplained
        days.append({"date": d.isoformat(),
                     "taxable_sales": money_float(part["shop"]),
                     "gross_taxable_sales": money_float(part["shop"] + back.get("shop", Decimal("0")) + unexplained),
                     "exempt_sales": money_float(part["exempt"]),
                     "zero_rated_sales": money_float(part["zero"]),
                     "tax_collected": money_float(dt["sales_tax"]), "tax_refunded": money_float(dt["refund_tax"]),
                     "net_tax": money_float(dt["tax"])})
    # input VAT: same source and day rule as the ledger's "Goods received" entry (finance/ledger.py)
    input_vat = Decimal("0")
    received_orders = 0
    pq = db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(("received", "partial")))
    if branch_id:
        pq = pq.filter(PurchaseOrder.branch_id == branch_id)
    orders_in_month = 0
    for po in pq.all():
        day = po.received_date or po.order_date
        if day and first <= day <= last:
            orders_in_month += 1
            if po.tax_amount:
                # the tax of the goods that arrived, the rule the ledger and the payable use (#1878)
                input_vat += po_tax_share(po)
    # goods that went back to the supplier took their share of that tax with them: the credit note carries it and the
    # payable drops by it, so it is no longer input VAT this pharmacy paid. A note belongs to the branch of the batch
    # it took the stock from, the same rule the ledger uses, or one branch's return would net off another's order.
    input_vat_gross = input_vat
    notes_applied = 0
    for n in db.query(SupplierCreditNote).all():
        day = n.created_at.date() if n.created_at else None
        if not (day and first <= day <= last and n.tax_amount):
            continue
        if branch_id:
            # the batch's branch; an older note with no batch falls back to its order's branch (see ledger._note_branch)
            branch_of_note = None
            if n.batch_id:
                b = db.query(MedicineBatch).filter(MedicineBatch.id == n.batch_id).first()
                branch_of_note = b.branch_id if b else None
            if branch_of_note is None and n.purchase_order_id:
                po = db.query(PurchaseOrder).filter(PurchaseOrder.id == n.purchase_order_id).first()
                branch_of_note = po.branch_id if po else None
            if branch_of_note != branch_id:
                continue
        input_vat -= D(n.tax_amount)
        notes_applied += 1
    days_total = money_float(input_vat)
    # Zero input VAT has three causes and the paper may not pick one of them (#2281): no purchase was recorded at all
    # (nobody entered anything - a gap, and the figure is `null`, not 0.00), the month's orders were recorded with no
    # tax on them (a fact about the invoices), or the supplier's credit notes took the tax back (a fact, but only when
    # notes exist). The reason travels as a named field so the sheet prints the cause instead of inferring it from the
    # value, the way a return that names its own figure has to.
    if not orders_in_month:
        input_vat_zero_reason = "not_recorded"
        input_vat_reported = None
    elif input_vat_gross == 0:
        input_vat_zero_reason = "no_tax_entered"
        input_vat_reported = 0.0
    elif days_total == 0 and notes_applied:
        input_vat_zero_reason = "wiped_by_credit_notes"
        input_vat_reported = 0.0
    else:
        input_vat_zero_reason = None
        input_vat_reported = days_total
    # the rate the month was actually charged at, read from the lines that were charged - the settings table keeps one
    # value with no history, so reading it would answer "what is the rate today" and print it against an old month
    # (#2210). A month with a missing or mixed rate answers null and says which, because a guard that reassures is
    # worse than a guard that asks.
    line_q = (db.query(SaleItem.tax_treatment, SaleItem.tax_rate_pct)
              .join(Sale, Sale.id == SaleItem.sale_id)
              .filter(Sale.created_at >= lo, Sale.created_at < hi, Sale.status.in_(("completed", "refunded"))))
    if branch_id:
        line_q = line_q.filter(Sale.branch_id == branch_id)
    taxable_lines = [(t, r) for t, r in line_q.all() if (t or "shop") == "shop"]
    rates_seen = sorted({float(r) for _t, r in taxable_lines if r is not None})
    without_rate = sum(1 for _t, r in taxable_lines if r is None)
    # the net of those lines, on the same per-line basis the base above is built from (`line_net_after_discount`), so
    # the sheet prints a figure beside the count and not a count alone: a return whose 98% of the base carries no
    # rate must say so with its money, not its row count (#2160). Taken as sold - a return takes its share off the
    # base above, not off this figure.
    without_rate_net = Decimal("0")
    if without_rate:
        sold_q = (db.query(Sale).options(joinedload(Sale.items))
                  .filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi))
        if branch_id:
            sold_q = sold_q.filter(Sale.branch_id == branch_id)
        for sale in sold_q.all():
            nets = line_net_after_discount(sale)
            for it in sale.items:
                if _line_has_no_rate(it):
                    without_rate_net += nets.get(it.id, Decimal("0"))
    # the returns that came off those lines come off this figure too, line by line, the same way they come off the
    # base above: a sheet whose two figures are on two different footings is the defect this whole paper is fixing
    # (#2160). They come off on the return's own date, the date the base took them off on, and each line is judged by
    # the rate its own sale line carries - not by whether that sale line was sold this month. A December return of a
    # November invoice's rate-less line came off the base and never off this figure, so the sheet printed a part
    # larger than its whole: base 0.00 beside a component of 200.00 (#2445). For the same reason the run is not gated
    # on this month having sold a rate-less line: a month that only takes one back still takes it off the base.
    rq = (db.query(SaleReturn).options(joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine))
          .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi))
    if branch_id:
        rq = rq.filter(SaleReturn.branch_id == branch_id)
    returns = rq.all()
    named = {ri.sale_item_id for ret in returns for ri in ret.items if ri.sale_item_id}
    sale_items = ({i.id: i for i in db.query(SaleItem).filter(SaleItem.id.in_(named)).all()}
                  if named else {})
    for ret in returns:
        for item_id, net in refund_net_by_sale_item(ret, ret.sale, sale_items).items():
            src = sale_items.get(item_id)
            if src is not None and _line_has_no_rate(src):
                without_rate_net -= net
    # Returns entered with the invoice first, then the whole-invoice refunds no return speaks for - the other way a
    # line comes back, and it carried the same hole (#2445).
    first_refund = first_refund_subquery(db)
    refund_at = refund_day(first_refund)
# the subquery has to be joined to the sale it speaks for: without the join condition the FROM clause
# carries both tables, so every refunded invoice pairs with every first-refund row and
# `lines_without_rate_net` below takes off a refund that belongs to another month's invoice (a November
# sale refunded in December came off November's rate-less net as well). The eight other readers of this
# subquery all join it - reports_refunds.py:53, reports_customer_books.py:50, reports_employee.py:77,
# vat_book.py:117 and :147, accounting.py:77 and :295, ledger.py:183 - this was the only one missing
# (#2432).
    back_q = (db.query(Sale).options(joinedload(Sale.items))
              .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
              .filter(Sale.status == "refunded", refund_at >= lo, refund_at < hi,
                      not_settled_by_returns(db)))
    if branch_id:
        back_q = back_q.filter(Sale.branch_id == branch_id)
    for sale in back_q.all():
        nets = line_net_after_discount(sale)
        for it in sale.items:
            if _line_has_no_rate(it):
                without_rate_net -= nets.get(it.id, Decimal("0"))
    if not taxable_lines:
        tax_rate, tax_rate_reason = None, "no_taxable_lines"
    elif without_rate:
        tax_rate, tax_rate_reason = None, "rate_not_stored"
    elif len(rates_seen) > 1:
        tax_rate, tax_rate_reason = None, "multiple_rates"
    else:
        tax_rate, tax_rate_reason = rates_seen[0], "single_rate"
    # refunds the ledger counted that no return row explains: money that went back with no document behind it, so the
    # VAT book could not say which treatment it came out of (#2210). The two figures are the same gap in net money and
    # in VAT, and they are compared against two different lines of the return.
    book_refund_net = sum((sum(day.values(), Decimal("0")) for day in book["refunds"].values()), Decimal("0"))
    refund_gap = (D(str(t["refund_total"])) - D(str(t["refund_tax"]))) - book_refund_net
    refund_gap_vat = D(str(t["refund_tax"])) - sum(book["refund_vat"].values(), Decimal("0"))
    return {
        "tax_rate": tax_rate, "tax_rate_reason": tax_rate_reason, "tax_rates_seen": rates_seen,
        "lines_without_rate": without_rate, "lines_without_rate_net": money_float(without_rate_net),
        "refund_gap": money_float(refund_gap), "refund_gap_vat": money_float(refund_gap_vat),
        "month": label, "branch_id": branch_id, "date_from": first.isoformat(), "date_to": last.isoformat(),
        "taxable_sales": money_float(split["shop"]),
        # the same base before the returns: `gross_taxable_sales - refunded_sales == taxable_sales` on a month whose
        # returns came out of the taxable bucket, which is the month this paper is printed for. A refund taken off an
        # exempt line is not a taxable refund, and subtracting the whole refund total from this figure would overstate
        # the gross; the split above is what keeps that honest (#2267).
        "gross_taxable_sales": money_float(split["shop"] + refund_split["shop"]),
        # the part of the month's sales that carries no VAT at all: it was missing from the answer entirely, so a
        # mixed month could not state its own exemption even after the taxable figure was read from the lines (#1915)
        "exempt_sales": money_float(split["exempt"]),
        "zero_rated_sales": money_float(split["zero"]),
        "refunded_sales": money_float(t["refund_total"] - t["refund_tax"]),
        # the three parts above are net of the refunds that came out of them, so the taxable one is already the month's
        # taxable base: on a month with no exempt goods it is the profit and loss revenue, as it always was
        "net_taxable_sales": money_float(split["shop"]),
        "tax_collected": money_float(t["sales_tax"]), "tax_refunded": money_float(t["refund_tax"]),
        "net_tax_due": money_float(t["tax"]), # "recorded" is about what was entered, not what is left: an order whose goods all came back still had its tax
        # entered, and saying otherwise would read as "nobody filled this in"
        # "recorded" is about what was entered, not what is left: an order received with no tax on it is a recorded
        # purchase with a real zero, and the reason field below says which zero it is (#2181, #2281)
        "input_vat_recorded": orders_in_month > 0, "input_vat": input_vat_reported,
        # why the input VAT is zero, and how many credit notes are behind it: `not_recorded` / `no_tax_entered` /
        # `wiped_by_credit_notes`, or null when the figure is not zero (#2281)
        "input_vat_zero_reason": input_vat_zero_reason, "supplier_credit_notes": notes_applied,
        # a net netted against purchases nobody entered is not a figure: when the input VAT is unrecorded the paper
        # cannot print a final payable either, or it says "not known" and "28.00" in the same breath (#2281)
        "net_vat_payable": None if input_vat_reported is None else money_float(t["tax"] - input_vat), "days": days,
        # what this month was closed with, beside what it computes to today; `null` when it is not closed (#1889)
        "closed": _closed_comparison(
            db, label, branch_id, t["tax"], input_vat_reported,
            None if input_vat_reported is None else money_float(t["tax"] - input_vat),
        ),
    }


def profit_loss_export(db: Session, month: Optional[str], branch_id: Optional[int], fmt: str, lang: str, current_user: User) -> Response:
    d = profit_loss(db, month, branch_id, current_user)
    ar = lang == "ar"
    t = (lambda en, a: a if ar else en)
    # paper is Arabic-Indic, data is data: the PDF prints Arabic-Indic money, the xlsx keeps numeric cells
    m = (lambda x: document_money(x, lang)) if fmt == "pdf" else (lambda x: f"{x:.2f}")
    # a percentage is a printed figure too: ٣٦٫٥ on paper, 36.5 in the spreadsheet
    pct = ((lambda x: document_digits(f"{x:.1f}", lang).replace(".", "\u066b")) if fmt == "pdf"
           else (lambda x: f"{x:.1f}"))  # ١٧٫٨ on paper, 17.8 in the spreadsheet
    rows = [
        [t("Revenue (net of tax, after refunds)", "الإيرادات (بدون الضريبة، بعد المرتجعات)"), m(d["revenue"])],
        [t("Cost of goods sold", "تكلفة البضاعة المباعة"), m(d["cogs"])],
        [t("Gross profit", "إجمالي الربح"), m(d["gross_profit"])],
        [t("Gross margin %", "هامش الربح الإجمالي %"), pct(d["gross_margin_pct"])],
    ]
    # The drawer difference is one of the expense rows above (#1571), so it is not repeated on a line of its own: the
    # rows an accountant adds up have to land on the net profit printed at the bottom, and a second row for the same
    # money made them miss it by exactly the variance. The split lives inside the row's label instead, where it
    # explains the figure rather than adding to it.
    shortage = d["drawer_variance"]["shift_shortage"] + d["drawer_variance"]["handover_shortage"]
    overage = d["drawer_variance"]["shift_overage"] + d["drawer_variance"]["handover_overage"]

    def category_label(cat: str) -> str:
        label = EXPENSE_AR.get(cat, cat) if ar else EXPENSE_EN.get(cat, cat)
        if cat == "drawer_variance":
            if shortage:
                label += t(f" (shortage {shortage:.2f})", f" (عجز {shortage:.2f})")
            if overage:
                label += t(f" (overage {overage:.2f})", f" (زيادة {overage:.2f})")
        return label

    rows += [[f"  {category_label(e['category'])}", m(e["amount"])] for e in d["expenses"]]
    rows += [
        [t("Total operating expenses", "إجمالي المصروفات التشغيلية"), m(d["total_expenses"])],
        [t("Estimated payroll (not recorded as an expense yet), deducted", "مرتبات تقديرية (لم تسجل كمصروف) محسومة"), m(d["info"]["payroll_estimate_deducted"])],
    ]
    rows += [
        [t("Net profit", "صافي الربح"), m(d["net_profit"])],
        [t("Net margin %", "هامش صافي الربح %"), pct(d["net_margin_pct"])],
        [t("Tax collected (owed to the tax authority, not revenue)", "الضريبة المحصلة (مستحقة للدولة وليست إيرادا)"), m(d["info"]["tax_collected"])],
        [t("Info: refunds made this month (already taken out of revenue)", "معلومة: مرتجعات هذا الشهر (محسومة من الإيرادات)"), m(d["info"]["refunds_total"])],
    ]
    headers = [t("Item", "البند"), t("Amount (EGP)", "المبلغ (ج.م)")]
    stamp = document_datetime(clock.now(), lang)
    month_text = document_month(d["month"], lang) if ar else d["month"]
    title = f"فارما كور: الأرباح والخسائر {month_text}" if ar else f"PharmaCore Profit and Loss {month_text}"
    subtitle = f"تاريخ الإصدار: {stamp}" if ar else f"Generated on {stamp}"
    if fmt == "pdf":
        return Response(content=build_pdf_report(title, subtitle, headers, rows, lang=lang), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=pharmacore_profit_loss_{d['month']}.pdf"})
    return Response(content=build_excel_report("الأرباح والخسائر" if ar else "profit_loss", headers, rows, lang=lang, money_cols=[1], text_cols=[0]),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_profit_loss_{d['month']}.xlsx"})


def _sold_in_window(db: Session, since: datetime, branch_id: Optional[int], show_cost: bool) -> tuple[dict, dict]:
    """Boxes, loose units, revenue and cost sold per medicine since `since`, with each medicine's pack size."""
    cols = [
        SaleItem.medicine_id,
        SaleItem.unit,
        func.sum(SaleItem.quantity),
        func.sum(SaleItem.line_total),
        Medicine.strips_per_box,      # the pack, read in the same statement: a return is converted with it below
        Medicine.tablets_per_strip,
    ]
    if show_cost:
        cols.append(func.coalesce(func.sum(SaleItem.quantity * func.coalesce(SaleItem.unit_cost, 0)), 0))
    iq = (
        db.query(*cols)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .join(Medicine, Medicine.id == SaleItem.medicine_id)
        .filter(Sale.status == "completed", Sale.created_at >= since)
    )
    if branch_id:
        iq = iq.filter(Sale.branch_id == branch_id)
    sold: dict[int, dict] = {}
    pack: dict[int, int] = {}
    for row in iq.group_by(SaleItem.medicine_id, SaleItem.unit, Medicine.strips_per_box, Medicine.tablets_per_strip).all():
        mid, unit, qty, total = row[0], row[1], row[2], row[3]
        pack[mid] = max(1, int(row[4] or 1) * int(row[5] or 1))
        r = sold.setdefault(mid, {"boxes": 0, "loose": 0, "revenue": Decimal("0"), "cost": Decimal("0")})
        r["boxes" if (unit or "box") == "box" else "loose"] += int(qty or 0)
        r["revenue"] += D(total or 0)
        if show_cost:
            r["cost"] += D(row[6] or 0)

    return sold, pack


def _apply_returns(db: Session, sold: dict, pack: dict, since: datetime, branch_id: Optional[int], show_cost: bool) -> None:
    """Take partial returns off what was sold, in the unit the customer handed back."""
    # a partial return on a still-completed invoice comes off what was sold (a fully returned invoice is already
    # out: its status is "refunded"). Same window as the sale rows, so a return never outruns its own sale.
    # a return is stored in the unit the customer handed back, which can be smaller than the line's unit: five
    # tablets back against a six-box line is a part of one box, not five boxes. Convert with the line's own pack
    # (recorded on the sale line) before subtracting, for the count and for the cost alike.
    rq = (
        db.query(SaleItem.medicine_id, SaleItem.unit, SaleReturnItem.unit, SaleReturnItem.quantity,
                 SaleReturnItem.amount, SaleItem.tablets_per_box, SaleItem.tablets_per_strip, SaleItem.unit_cost)
        .select_from(SaleReturnItem)
        .join(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed", Sale.created_at >= since)
    )
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    for mid, line_unit, ret_unit, qty, amount, line_tpb, line_tps, line_cost in rq.all():
        r = sold.get(mid)
        if r is None:
            continue
        tpb_line = int(line_tpb or 0) or pack.get(mid, 1)  # 0 on a line written before the pack was recorded
        ru = ret_unit or line_unit or "box"
        tablets = int(qty or 0) * (tpb_line if ru == "box" else int(line_tps or 1) if ru == "strip" else 1)
        r["revenue"] -= D(amount or 0)
        if show_cost:
            r["cost"] -= (D(line_cost or 0) * D(tablets) / D(tpb_line)) if (line_unit or "box") == "box" \
                else (D(line_cost or 0) * D(tablets))
        if (line_unit or "box") == "box":
            whole, rest = divmod(tablets, tpb_line)
            r["boxes"] -= whole
            if rest:  # a part of a box came back: the box it was opened from is a box of loose tablets now
                r["boxes"] -= 1
                r["loose"] += tpb_line - rest
        else:
            r["loose"] -= tablets



def _stock_on_hand(db: Session, branch_id: Optional[int]) -> dict:
    """Whole boxes plus loose tablets per medicine, with its cost value."""
    # stock is whole boxes PLUS loose tablets (the serialize_medicine rule): a medicine holding only the
    # loose tablets of opened boxes is still slow-moving stock, and its value includes the loose share
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    loose_boxes = MedicineBatch.loose_units * 1.0 / tpb
    bq = db.query(MedicineBatch.medicine_id,
                  func.coalesce(func.sum(MedicineBatch.quantity), 0),
                  func.coalesce(func.sum(loose_boxes), 0.0),
                  func.coalesce(func.sum((MedicineBatch.quantity + loose_boxes) * MedicineBatch.purchase_price), 0)).join(
        Medicine, Medicine.id == MedicineBatch.medicine_id).filter(
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0), MedicineBatch.status == "active", MedicineBatch.expiry_date > clock.today())
    if branch_id:
        bq = bq.filter(MedicineBatch.branch_id == branch_id)
    # round the float share before flooring: 7 + 3 loose of 10 can sum one ulp under a whole box
    stock = {mid: (int(D(q or 0) + D(round(float(ls or 0), 6))), D(v or 0))
             for mid, q, ls, v in bq.group_by(MedicineBatch.medicine_id).all()}
    return stock


def _last_sale_dates(db: Session, branch_id: Optional[int], slow_ids: list[int]) -> dict:
    """When each of these medicines last sold, so a slow mover can say how long it has sat."""
    if not slow_ids:
        return {}
    return dict(
        db.query(SaleItem.medicine_id, func.max(Sale.created_at)).join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed", SaleItem.medicine_id.in_(slow_ids),
                *([Sale.branch_id == branch_id] if branch_id else [])).group_by(SaleItem.medicine_id).all()
    )


def _movement_name(m: Medicine) -> dict:
    return {"medicine_id": m.id, "name_en": m.name_en, "name_ar": m.name_ar, "barcode": m.barcode, "category": m.category}


def _movement_scope(db: Session, branch_id: Optional[int], current_user: User) -> bool:
    """Who may read the report, and whether the reader may see cost and profit."""
    if not effective_roles(current_user) & {"admin", "pharmacist", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    check_branch(db, branch_id)
    return can_see_profit(current_user)


def _inactive_medicine_ids(db: Session) -> set:
    """Active filter without a giant IN list: SQLite refuses more than 32,766 bound values, and a 100k catalogue
    used to crash this report. Inactive medicines are few, so read those ids instead."""
    return {r[0] for r in db.query(Medicine.id).filter(Medicine.is_active == False).all()}  # noqa: E712


def _ranked_sellers(sold: dict, inactive: set, limit: int) -> list:
    """The best sellers: most revenue first, then most boxes, ignoring inactive medicines and rows that sold nothing."""
    return sorted(((mid, r) for mid, r in sold.items() if mid not in inactive and (r["boxes"] > 0 or r["loose"] > 0)),
                  key=lambda kv: (kv[1]["revenue"], kv[1]["boxes"]), reverse=True)[:limit]


def _slow_movers(stock: dict, sold: dict, inactive: set, show_cost: bool) -> list:
    """Stocked products that did not sell in the window, largest holding first: by cost when the reader may see it,
    otherwise by quantity."""
    return sorted(((mid, qty, value) for mid, (qty, value) in stock.items() if mid not in sold and mid not in inactive),
                  key=lambda x: x[2] if show_cost else Decimal(x[1]), reverse=True)


def _movement_top_rows(ranked: list, meds: dict, show_cost: bool) -> list:
    rows = []
    for mid, r in ranked:
        if mid not in meds:
            continue
        row = {**_movement_name(meds[mid]), "boxes_sold": r["boxes"], "loose_units_sold": r["loose"], "revenue": money_float(r["revenue"])}
        if show_cost:
            row["profit"] = money_float(r["revenue"] - r["cost"])
        rows.append(row)
    return rows


def _movement_slow_rows(slow_pick: list, meds: dict, last_sale: dict, show_cost: bool) -> list:
    rows = []
    for mid, qty, value in slow_pick:
        if mid not in meds:
            continue
        ls = last_sale.get(mid)
        row = {**_movement_name(meds[mid]), "stock_boxes": qty, "last_sale": ls.date().isoformat() if ls else None,
               "days_since_last_sale": (clock.today() - ls.date()).days if ls else None}
        if show_cost:
            row["stock_cost_value"] = money_float(value)
        rows.append(row)
    return rows


def product_movement(db: Session, days: int, branch_id: Optional[int], limit: int, current_user: User) -> dict:
    """Best sellers in the last N days, and slow movers: stocked products that did not sell in that window."""
    show_cost = _movement_scope(db, branch_id, current_user)
    since = datetime.combine(clock.today() - timedelta(days=days - 1), datetime.min.time())

    sold, pack = _sold_in_window(db, since, branch_id, show_cost)
    _apply_returns(db, sold, pack, since, branch_id, show_cost)
    stock = _stock_on_hand(db, branch_id)

    inactive = _inactive_medicine_ids(db)
    ranked = _ranked_sellers(sold, inactive, limit)
    slow_all = _slow_movers(stock, sold, inactive, show_cost)
    slow_pick = slow_all[:limit * 2]

    # Only the rows that are shown are loaded (at most 3 x limit medicines).
    wanted = [mid for mid, _ in ranked] + [mid for mid, _, _ in slow_pick]
    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(wanted)).all()} if wanted else {}

    last_sale = _last_sale_dates(db, branch_id, [mid for mid, _, _ in slow_pick])
    out = {"days": days, "branch_id": branch_id,
           "top": _movement_top_rows(ranked, meds, show_cost),
           "slow": _movement_slow_rows(slow_pick, meds, last_sale, show_cost),
           "slow_total": len(slow_all)}
    if show_cost:
        out["slow_stock_cost_value"] = money_float(sum((v for _, _, v in slow_all), Decimal("0")))
    return out
