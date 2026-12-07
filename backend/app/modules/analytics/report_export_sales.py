"""The sales exports: the period's sales, by medicine and by customer.

Moved out of report_export.py without a change of behaviour. report_export imports these names back, so
anything that imported or patched them there still resolves.
"""
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.core.permissions import can_see_profit
from app.models import Sale
from app.modules.analytics import report_export_core
from app.modules.analytics.report_export_core import (
    ExportRequest, Sheet, _money, _open_range, _sum, day_bounds, report_period,
)
from app.modules.finance.accounting import return_profit_effects, returned_profit_by_sale
from app.shared.services import D

def _sales_sheet(req: ExportRequest) -> Sheet:
    # #1200: the ledger counts a sale on the day it was made whether or not it was refunded later
    # (accounting.sale_effects), so the export lists refunded invoices too. Status says so and
    # Net of returns lands them at 0.00 on their own day.
    query, period, lo, hi = _sales_query(req)
    headers = ["Invoice", "Date", "Cashier", "Payment", "Total (EGP)", "Profit before returns (EGP)",
               "Profit in period (EGP)", "Invoice net of returns (EGP)", "Status"]
    shown = query.limit(report_export_core.SALES_EXPORT_CAP).all()
    ret_prof = returned_profit_by_sale(req.db, [s.id for s in shown])
    win = return_profit_effects(req.db, lo, hi, req.branch_id)
    rows = _sales_rows(req, shown, ret_prof, win)
    _append_totals_rows(req, query, shown, ret_prof, win, rows)
    if not can_see_profit(req.user):
        # a pharmacist sells without seeing what the shop makes: both profit columns leave, nothing else moves
        return _without_profit(headers, rows, period)
    return Sheet(headers, rows, money_cols=[4, 5, 6, 7], text_cols=[0, 1], period=period)


def _sales_query(req: ExportRequest):
    """The sales the sheet lists, the period title, and the window bounds (None when the file is unbounded)."""
    query = req.db.query(Sale).options(joinedload(Sale.cashier)).filter(
        Sale.status.in_(("completed", "refunded"))).order_by(Sale.created_at.desc())
    if req.branch_id:
        query = query.filter(Sale.branch_id == req.branch_id)
    period = ""
    lo = hi = None
    if req.date_from or req.date_to:
        start, end = report_period(30, req.date_from, req.date_to) if (req.date_from and req.date_to) else _open_range(req.date_from, req.date_to)
        lo, hi = day_bounds(start, end)
        query = query.filter(Sale.created_at >= lo, Sale.created_at < hi)
        period = req.range_title(start, end)
    return query, period, lo, hi


def _sales_rows(req: ExportRequest, shown: list, ret_prof: dict, win: dict) -> list[list]:
    """One row per listed invoice, with both profit columns.

    #1202: "Profit in period" is the ledger's own basis: the invoice's profit less the returns RECORDED IN THIS
    WINDOW, so the total equals the P&L for the same days even when a return lands on a later day than its sale.
    "Invoice net of returns" stays invoice-centric: the invoice minus every return recorded against it, whenever
    that happened. "Profit before returns" is the figure it was written at.
    """
    def in_window_effect(sale_id) -> Decimal:
        r = win.get(sale_id)
        return (r["amount"] - r["tax"] - r["cost"]) if r else Decimal("0")

    def profit(sale: Sale, net: bool) -> Decimal:
        gross = D(sale.total_amount) - D(sale.tax_amount) - D(sale.total_cost)
        return gross - in_window_effect(sale.id) if net else gross

    return [
        [
            s.invoice_number,
            s.created_at.strftime("%Y-%m-%d %H:%M"),
            req.name(s.cashier, "full_name_en", "full_name_ar"),
            req.value(s.payment_method),
            f"{s.total_amount:.2f}",
            _money(profit(s, False)),
            _money(profit(s, True)),
            _money(D(s.total_amount) - D(str(ret_prof.get(s.id, {}).get("amount", 0)))),
            req.value(s.status),
        ]
        for s in shown
    ]


def _append_totals_rows(req: ExportRequest, query, shown: list, ret_prof: dict, win: dict, rows: list) -> None:
    """The extra rows under the list: returns of earlier invoices, the total, and the cut note.

    Totals cover every matching sale, not only the rows listed, so they equal the on-screen figures.
    """
    count, amount, tax, cost = query.order_by(None).with_entities(
        func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0),
        func.coalesce(func.sum(Sale.tax_amount), 0.0), func.coalesce(func.sum(Sale.total_cost), 0.0)).one()
    if not (count or win):
        return
    if count > len(shown):  # the returns of the invoices the sheet could not list still belong in the totals
        ret_prof = returned_profit_by_sale(req.db, [i for (i,) in query.order_by(None).with_entities(Sale.id).all()])
    returned = _sum(r["amount"] for r in ret_prof.values())
    gross_profit = D(amount) - D(tax) - D(cost)
    effect = _sum((v["amount"] - v["tax"] - v["cost"]) for v in win.values())
    # a return booked in this window whose invoice was sold before it: the ledger takes its profit back here,
    # so the sheet needs the same line or its total would claim a tie it does not have (a day that only holds
    # returns of earlier invoices is not an empty day in the books)
    listed_ids = {s.id for s in shown}
    earlier_effect = _sum((v["amount"] - v["tax"] - v["cost"]) for sid, v in win.items() if sid not in listed_ids)
    # it sits above the total, as one of the things the total is made of, and says so: read after the
    # total it looked like a second subtraction of a figure the total already contained
    if earlier_effect:
        rows.append([req.pick("Returns on invoices outside this period (included in the total)",
                              "مرتجعات فواتير خارج الفترة (محسوبة في الإجمالي)"),
                     "", "", "", "", "", _money(-earlier_effect), "", ""])
    rows.append([req.total_label(), f"{count} " + req.pick("invoices", "فاتورة") if count else "", "", "",
                 _money(amount), _money(gross_profit), _money(gross_profit - effect),
                 _money(D(amount) - returned), ""])
    if count > report_export_core.SALES_EXPORT_CAP:
        rows.append([req.limited_note(count, "invoices", "فاتورة")] + [""] * 8)


def _without_profit(headers: list[str], rows: list[list], period: str) -> Sheet:
    """The same sheet with both profit columns dropped, for a user who may not see the shop's profit."""
    keep = [i for i, h in enumerate(headers) if not h.startswith("Profit")]
    money = [n for n, i in enumerate(keep) if headers[i] in ("Total (EGP)", "Invoice net of returns (EGP)")]
    return Sheet([headers[i] for i in keep], [[r[i] for i in keep] for r in rows],
                 money_cols=money, text_cols=[0, 1], period=period)


def _sales_by_medicine_sheet(req: ExportRequest) -> Sheet:
    """The whole per-medicine sales table for the period, net of refunds, with a totals row that equals the
    analytics summary and the day sheets for the same dates."""
    from app.modules.analytics.reports_service import _Scope, medicine_rows
    start, end = _open_range(req.date_from, req.date_to)
    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = medicine_rows(req.db, _Scope(req.branch_id, lo, hi))
    rows.sort(key=lambda r: (-D(r["revenue"]), r["medicine_id"]))
    show_profit = can_see_profit(req.user)
    headers = ["Medicine", "Unit", "Units Sold", "Revenue (EGP)"]
    if show_profit:
        headers.append("Profit (EGP)")
    body = []
    for r in rows:
        name = (r["name_ar"] or r["name_en"]) if req.ar else (r["name_en"] or r["name_ar"])
        line = [name, req.value(r["unit"]), str(r["units_sold"]), _money(r["revenue"])]
        if show_profit:
            line.append(_money(r["profit"]))
        body.append(line)
    # Units are counted per medicine in its own smallest unit, so a total across a mixed period would add boxes to
    # tablets. The TOTAL row says nothing there and the breakdown follows underneath, one row per unit.
    by_unit: dict = {}
    for r in rows:
        by_unit[r["unit"]] = by_unit.get(r["unit"], 0) + r["units_sold"]
    mixed = len(by_unit) > 1
    total_units = sum(r["units_sold"] for r in rows)
    total_revenue = sum((D(r["revenue"]) for r in rows), Decimal("0"))
    total = [req.total_label(), "", "-" if mixed else str(total_units), _money(total_revenue)]
    if show_profit:
        total.append(_money(sum((D(r["profit"]) for r in rows), Decimal("0"))))
    body.append(total)
    if mixed:
        for unit, qty in sorted(by_unit.items()):
            line = ["", req.value(unit), str(qty), ""]
            if show_profit:
                line.append("")
            body.append(line)
    sheet = Sheet(headers, body, money_cols=[3] + ([4] if show_profit else []), text_cols=[0, 1], period=req.range_title(start, end))
    return sheet
def _sales_by_customer_sheet(req: ExportRequest) -> Sheet:
    """Every customer who bought in the period, with the totals that tie to the ledger for the same window."""
    from app.modules.analytics.reports_service import sales_by_customer_report
    # the report owns the default window (last 90 days) and the date checks, so the sheet asks it rather than
    # opening the range here: _open_range would default to year 1 and the export guard refuses that
    data = sales_by_customer_report(req.branch_id, req.date_from, req.date_to, req.db, req.user)
    start, end = date.fromisoformat(data["period"]["from"]), date.fromisoformat(data["period"]["to"])
    headers = ["Customer", "Phone", "Invoices", "Revenue (EGP)", "Debt (EGP)", "Last Purchase"]
    body = []
    for r in data["rows"]:
        name = (r["name_ar"] or r["name_en"]) if req.ar else (r["name_en"] or r["name_ar"])
        body.append([name, r["phone"] or "", str(r["invoices"]), _money(r["revenue"]), _money(r["debt_balance"]),
                     (r["last_purchase"] or "")[:10]])
    t = data["totals"]
    body.append([req.total_label(), "", str(t["invoices"]), _money(t["revenue"]),
                 _money(sum((D(r["debt_balance"]) for r in data["rows"]), Decimal("0"))), ""])
    return Sheet(headers, body, money_cols=[3, 4], text_cols=[0, 1, 5], period=req.range_title(start, end))
