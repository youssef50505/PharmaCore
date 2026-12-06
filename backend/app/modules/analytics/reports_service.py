"""Analytics reports: sales analytics, branch comparison, expiry by branch, employee sales and export."""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from fastapi import Response
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, joinedload
from app.core import clock
from app.modules.finance.accounting import cashier_effects, pct_change, sale_effects, totals as acct_totals
from app.models import (Branch, Customer, Medicine, MedicineBatch, PurchaseOrder, Sale, SaleItem, SaleReturn, SaleReturnItem,
                         StockMovement, Supplier, SupplierPayment, SystemSetting, User)
from app.core.permissions import can_see_profit, effective_roles, permissions_for
from app.modules.analytics.report_export import (
    ExportRequest,
    build_sheet,
    excel_title,
    finish_sheet,
    pct_of,
    report_period,
)
from app.core.monthcheck import check_year_month
from app.core.security import in_own_branch
from app.shared.services import D, build_excel_report, build_pdf_report, money_float, unit_cost_share
from app.core.errors import ApiError

from app.modules.analytics.reports_schemas import _Scope
from app.modules.analytics.reports_refunds import (  # noqa: F401  moved out; the names stay importable from here
    _refund_adjustments, _refund_window, _refunded_invoice_items, _returned_items,
)
from app.modules.analytics.reports_medicine import (  # noqa: F401  moved out; the names stay importable from here
    _medicine_totals, _tablets_per_box, medicine_leaders, medicine_rows, smallest_units,
)
from app.modules.analytics.reports_employee import (  # noqa: F401  moved out; the names stay importable from here
    _add_loose_return_invoices, _add_return_refunds, _add_whole_invoice_refunds, _completed_sales_buckets,
    _employee_bucket, _employee_entries, _employee_totals, employee_performance,
)
from app.modules.analytics.reports_customer_books import (  # noqa: F401  moved out; the names stay importable from here
    _customer_book, _customer_rows, _customer_sale_books, _customer_totals, _net_of_tax,
    _subtract_return_refunds, _subtract_whole_invoice_refunds,
)
from app.modules.analytics.reports_supplier_books import (  # noqa: F401  moved out; the names stay importable from here
    _supplier_book, _supplier_books, _supplier_rows, _supplier_totals,
)
from app.modules.analytics.reports_expiry import (  # noqa: F401  moved out; the names stay importable from here
    _expiry_action_row, _expiry_action_totals, _near_expiry_days, expiry_action_report, expiry_by_branch,
)


def net_figures(rows: list[dict]) -> dict:
    """Sales (gross, with tax), profit and invoice count from accounting rows. A refund counts negative on the day
    it was made; the sale keeps counting on its sale day (docs/accounting-rules.md)."""
    t = acct_totals(rows)
    # invoices: sales made, minus invoices refunded in full (a partial return does not cancel the invoice)
    cancelled = sum(r["count"] for r in rows if r["sign"] < 0 and r.get("whole"))
    return {"sales": t["sales_total"] - t["refund_total"], "profit": t["revenue"] - t["cogs"], "count": t["invoices"] - cancelled}


def sales_totals(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    return net_figures(sale_effects(db, start, end, branch_id))


def category_breakdown(db: Session, scope: _Scope) -> list[dict]:
    """Revenue, units (tablets when the medicine splits) and profit per category, net of refunds."""
    totals = _medicine_totals(db, scope)
    cat: dict = {}
    ids = sorted(i for i in totals if i is not None)
    for i in range(0, len(ids), 500):  # only medicines sold in the window
        for m in db.query(Medicine.id, Medicine.category, Medicine.strips_per_box, Medicine.tablets_per_strip).filter(Medicine.id.in_(ids[i:i + 500])):
            cat[m.id] = (m.category, max(1, m.strips_per_box or 1) * max(1, m.tablets_per_strip or 1))
    out: dict = {}
    for mid, t in totals.items():
        if mid not in cat:
            continue
        category, per_box = cat[mid]
        r = out.setdefault(category, {"revenue": Decimal("0"), "units": 0, "profit": Decimal("0")})
        r["revenue"] += t["revenue"]
        r["profit"] += t["profit"]
        r["units"] += t["box_qty"] * per_box + t["loose_qty"]
    rows = [{"category": c, "revenue": money_float(v["revenue"]), "units": int(v["units"]), "profit": money_float(v["profit"])}
            for c, v in out.items()]
    return sorted(rows, key=lambda r: r["revenue"], reverse=True)


def period_comparison(db: Session, scope: _Scope, count: int, d_start: date, d_end: date, total_sales: Decimal, total_profit: Decimal) -> dict:
    """The period block, the previous period of the same length, the change in percent and the daily series."""
    days = (d_end - d_start).days + 1
    prev = sales_totals(db, scope.start - timedelta(days=days), scope.start, scope.branch_id)
    daily: dict[date, dict] = {d_start + timedelta(days=i): {"sales": Decimal("0"), "profit": Decimal("0"), "invoices": 0} for i in range(days)}
    day_rows: dict[date, list] = {}
    for r in sale_effects(db, scope.start, scope.end, scope.branch_id, by_day=True):
        day_rows.setdefault(r["day"], []).append(r)
    for d, rows_ in day_rows.items():
        row = daily.get(d)
        if row is not None:
            f = net_figures(rows_)
            row["sales"], row["profit"], row["invoices"] = f["sales"], f["profit"], f["count"]
    prev_avg = prev["sales"] / D(prev["count"]) if prev["count"] else Decimal("0")
    cur_avg = total_sales / D(count) if count else Decimal("0")
    return {
        "period": {"date_from": d_start.isoformat(), "date_to": d_end.isoformat(), "days": days},
        "previous_period": {
            "date_from": (d_start - timedelta(days=days)).isoformat(),
            "date_to": (d_start - timedelta(days=1)).isoformat(),
            "total_sales": money_float(prev["sales"]),
            "total_profit": money_float(prev["profit"]),
            "total_transactions": prev["count"],
            "avg_ticket": money_float(prev_avg),
        },
        "change_pct": {
            "total_sales": pct_change(total_sales, prev["sales"]),
            "total_profit": pct_change(total_profit, prev["profit"]),
            "total_transactions": pct_change(D(count), D(prev["count"])),
            "avg_ticket": pct_change(cur_avg, prev_avg),
        },
        "daily": [
            {"date": d.isoformat(), "sales": money_float(v["sales"]), "profit": money_float(v["profit"]), "invoices": v["invoices"]}
            for d, v in daily.items()
        ],
    }


def without_profit(result: dict) -> None:
    """Profit is for the owner only. Sales and quantities stay visible."""
    def strip(rows):
        return [{k: v for k, v in r.items() if k != "profit"} for r in rows]

    result["summary"].pop("total_profit", None)
    result["highest_profit"] = []
    for key in ("most_sold", "least_sold", "category_breakdown"):
        result[key] = strip(result[key])
    if "period" in result:
        result["previous_period"].pop("total_profit", None)
        result["change_pct"].pop("total_profit", None)
        result["daily"] = strip(result["daily"])


ANALYTICS_DEFAULT_DAYS = 90


_PAGE = "reports"
_REPORTS_PAGE_EXPORTS = {"sales", "sales_by_medicine", "sales_by_customer", "expiry_action", "inventory", "low_stock", "financial", "suppliers", "purchases", "purchases_by_supplier", "daily_profit", "payables_aging"}


def check_export_access(report_type: str, user: User) -> None:
    if report_type == "notifications":
        pass  # the log is scoped per user (role, branch, muted types) by visible_notifications
    elif report_type == "attendance":
        # the payroll sheet follows the attendance report's own permission (owner, shift manager, overrides)
        if not permissions_for(user).get("view_staff"):
            raise ApiError(403, "permission_required", "Permission denied. Required permission: view_staff")
    elif not effective_roles(user) & {"admin", "pharmacist", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    # Exports that belong to the Reports page follow that page; the ones launched from another page
    # (financial from Finance, notifications from Notifications, expired from Expirations) keep their own.
    pages = permissions_for(user)["pages"]
    if report_type in _REPORTS_PAGE_EXPORTS and "reports" not in pages and not (
            report_type == "financial" and "finance" in pages):
        raise ApiError(403, "page_forbidden", f"Permission denied. No access to the {_PAGE} page.")
    # A page the owner took away stays taken away in exports too: the expired report is the
    # Expirations page's own data (its button lives there), so denying page:expirations must
    # deny this export as well - the role gate alone left it open (same class as the page-deny
    # fix in app.core.access.require_page_roles).
    if report_type == "expired" and "expirations" not in permissions_for(user)["pages"]:
        raise ApiError(403, "page_forbidden", "Permission denied. No access to the expirations page.")
    if report_type in ("financial", "daily_profit") and not can_see_profit(user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")
    if report_type == "payables_aging" and not effective_roles(user) & {"admin"}:  # owner-only: supplier money
        raise ApiError(403, "report_forbidden", "Permission denied.")


def check_branch(db: Session, branch_id: Optional[int]) -> None:
    """An unknown branch id is a 400, not an empty report that looks like a quiet branch. 0 and negative ids are
    unknown too (they used to fall through `if branch_id:` and silently report every branch)."""
    if branch_id is not None and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")


def employee_sales_report(branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date], user_id: Optional[int], db: Session, current_user: User):
    check_branch(db, branch_id)
    start, end = report_period(30, date_from, date_to)
    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = _completed_sales_buckets(db, lo, hi, branch_id, user_id)
    _add_whole_invoice_refunds(db, rows, lo, hi, branch_id, user_id)
    _add_return_refunds(db, rows, lo, hi, branch_id, user_id)
    _add_loose_return_invoices(db, rows, lo, hi, branch_id, user_id)
    employees = _employee_entries(db, rows)
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "branch_id": branch_id,
        "employees": employees,
        "totals": _employee_totals(employees),
    }


def reports_analytics(branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date], all_time: bool, db: Session, current_user: User):
    check_branch(db, branch_id)
    has_period = date_from is not None or date_to is not None or not all_time
    d_start = d_end = period_start = period_end = None
    if has_period:
        d_start, d_end = report_period(ANALYTICS_DEFAULT_DAYS, date_from, date_to)
        period_start = datetime.combine(d_start, datetime.min.time())
        period_end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    scope = _Scope(branch_id, period_start, period_end)

    # Only the columns the totals and the daily series need: loading whole Sale rows made
    # the all-time report hydrate every sale as an ORM object (seconds at 200k sales).
    # Net of refunds on the refund day (accounting.sale_effects); all-time uses an open window.
    fig = net_figures(sale_effects(
        db, period_start or datetime(1970, 1, 1), period_end or datetime(2100, 1, 1), branch_id))
    total_sales, total_profit, n_sales = fig["sales"], fig["profit"], fig["count"]

    most_sold, least_sold, highest_profit = medicine_leaders(db, scope)
    result = {
        "summary": {
            "total_sales": money_float(total_sales),
            "total_profit": money_float(total_profit),
            "total_transactions": n_sales,
            "avg_ticket": money_float(total_sales / D(n_sales)) if n_sales else 0.0,
        },
        "most_sold": most_sold,
        "least_sold": least_sold,
        "highest_profit": highest_profit,
        "employee_performance": employee_performance(db, scope),
        "category_breakdown": category_breakdown(db, scope),
    }
    if has_period:
        result.update(period_comparison(db, scope, n_sales, d_start, d_end, total_sales, total_profit))
    if not can_see_profit(current_user):
        without_profit(result)
    return result


def sales_by_medicine_report(branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date],
                             db: Session, current_user: User):
    """Every medicine sold in the period, net of refunds, with the period totals the other reports show.

    The analytics report only lists the leaders; this one is the whole table, and its totals are meant to equal
    the analytics summary, the day sheets and the ledger for the same period - the test that pins it is
    tests/test_sales_by_medicine_report.py.
    """
    check_branch(db, branch_id)
    d_start, d_end = report_period(ANALYTICS_DEFAULT_DAYS, date_from, date_to)
    scope = _Scope(branch_id, datetime.combine(d_start, datetime.min.time()),
                   datetime.combine(d_end + timedelta(days=1), datetime.min.time()))
    rows = medicine_rows(db, scope)
    rows.sort(key=lambda r: (-D(r["revenue"]), r["medicine_id"]))
    # Each row counts in its own smallest unit: a medicine that does not split counts in boxes, one that does in
    # tablets. Adding the two is a number of nothing (3 boxes + 45 tablets is not 48), so the period total is only
    # given when every medicine in it is counted the same way, and the per-unit breakdown always is.
    by_unit: dict = {}
    for r in rows:
        by_unit[r["unit"]] = by_unit.get(r["unit"], 0) + r["units_sold"]
    totals = {
        "medicines": len(rows),
        "units_sold": (next(iter(by_unit.values())) if len(by_unit) == 1 else (0 if not by_unit else None)),
        "units_by_unit": [{"unit": unit, "units_sold": qty} for unit, qty in sorted(by_unit.items())],
        "revenue": money_float(sum((D(r["revenue"]) for r in rows), Decimal("0"))),
        "profit": money_float(sum((D(r["profit"]) for r in rows), Decimal("0"))),
    }
    if not can_see_profit(current_user):
        for r in rows:
            r.pop("profit", None)
        totals.pop("profit", None)
    return {
        "period": {"from": d_start.isoformat(), "to": d_end.isoformat(), "days": (d_end - d_start).days + 1},
        "rows": rows,
        "totals": totals,
    }
def sales_by_customer_report(branch_id: Optional[int], date_from: Optional[date], date_to: Optional[date],
                             db: Session, current_user: User):
    """Every customer who bought in the period: invoices, revenue net of tax and of the refunds made in the period,
    and the debt they still owe. Sales with no customer are one row, so the totals always tie to the ledger.

    Same days as accounting.sale_effects: a refunded invoice keeps its sale day and the refund lands on its own
    day; an invoice settled through returns is booked per return. tests/test_sales_by_customer_report.py pins the
    totals to the ledger and to the analytics summary for the same window.
    """
    check_branch(db, branch_id)
    d_start, d_end = report_period(ANALYTICS_DEFAULT_DAYS, date_from, date_to)
    lo = datetime.combine(d_start, datetime.min.time())
    hi = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    books = _customer_sale_books(db, lo, hi, branch_id)
    _subtract_whole_invoice_refunds(db, books, lo, hi, branch_id)
    _subtract_return_refunds(db, books, lo, hi, branch_id)
    rows = _customer_rows(db, books)
    return {"period": {"from": d_start.isoformat(), "to": d_end.isoformat(), "days": (d_end - d_start).days + 1},
            "rows": rows, "totals": _customer_totals(rows, books)}


def purchases_by_supplier_report(date_from: Optional[date], date_to: Optional[date], db: Session, current_user: User):
    """What the pharmacy bought from and paid to each supplier in the period, on the supplier statement's own
    basis: what was actually received (received quantity x unit cost, plus the supplier invoice's VAT) on the
    order day, and the payments made in the window. The months of a period add up to the whole period, and the
    all-time figures equal suppliers_service.supplier_statement's total_purchased and total_paid, so a supplier
    can be handed this row instead of the statement.

    Supplier accounts are pharmacy-wide: a PO's branch says where the goods landed, not who is owed, so there
    is no branch filter here (payables aging is the same). The balance due is the supplier's balance now, not
    a period figure, so it is reported as such and never added into the period's movement.
    """
    d_start, d_end = report_period(ANALYTICS_DEFAULT_DAYS, date_from, date_to)
    lo = datetime.combine(d_start, datetime.min.time())
    hi = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    rows = _supplier_rows(db, _supplier_books(db, d_start, d_end, lo, hi))
    return {"period": {"from": d_start.isoformat(), "to": d_end.isoformat(), "days": (d_end - d_start).days + 1},
            "rows": rows, "totals": _supplier_totals(rows)}


def _branch_net_figures(db: Session, lo: datetime, hi: datetime) -> dict:
    """Sales, profit and invoice count per branch for one window."""
    by_branch: dict[int, list] = {}
    for r in sale_effects(db, lo, hi):
        by_branch.setdefault(r["branch_id"], []).append(r)
    return {b: net_figures(rows_) for b, rows_ in by_branch.items()}


def _branch_comparison_row(branch, cur: dict, prev: dict, show_profit: bool) -> dict:
    """One branch's row: this period against the one before it, with profit only for those who may see it."""
    row = {
        "branch_id": branch.id,
        "name_en": branch.name_en,
        "name_ar": branch.name_ar,
        "total_sales": money_float(cur["sales"]),
        "invoices": cur["count"],
        "avg_ticket": money_float(cur["sales"] / D(cur["count"])) if cur["count"] else 0.0,
        "previous_sales": money_float(prev["sales"]),
        "sales_change_pct": pct_change(cur["sales"], prev["sales"]),
    }
    if show_profit:
        row["total_profit"] = money_float(cur["profit"])
        row["margin_pct"] = float(pct_of(cur["profit"], cur["sales"]))
        row["profit_change_pct"] = pct_change(cur["profit"], prev["profit"])
    return row


def branch_comparison(date_from: Optional[date], date_to: Optional[date], db: Session, current_user: User):
    d_start, d_end = report_period(30, date_from, date_to)
    days = (d_end - d_start).days + 1
    start = datetime.combine(d_start, datetime.min.time())
    end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    prev_start = start - timedelta(days=days)

    cur, prev = _branch_net_figures(db, start, end), _branch_net_figures(db, prev_start, start)
    show_profit = can_see_profit(current_user)
    rows = []
    for b in db.query(Branch).filter(~Branch.code.like("~deleted~%")).order_by(Branch.id).all():
        c = cur.get(b.id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
        p = prev.get(b.id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
        rows.append(_branch_comparison_row(b, c, p, show_profit))
    total_sales = sum((D(r["total_sales"]) for r in rows), Decimal("0"))
    for r in rows:
        r["share_pct"] = float(pct_of(D(r["total_sales"]), total_sales))
    rows.sort(key=lambda r: r["total_sales"], reverse=True)
    return {
        "period": {"date_from": d_start.isoformat(), "date_to": d_end.isoformat(), "days": days},
        "branches": rows,
        "totals": {
            "total_sales": money_float(total_sales),
            "invoices": sum(r["invoices"] for r in rows),
            **({"total_profit": money_float(sum((D(r["total_profit"]) for r in rows), Decimal("0")))} if show_profit else {}),
        },
    }


def export_report(report_type: str, fmt: str, branch_id: Optional[int], month: Optional[str], date_from: Optional[date], date_to: Optional[date], lang: str, db: Session, current_user: User, _guard: None):
    check_export_access(report_type, current_user)
    if month:  # only the attendance sheet reads it, but a bad month must never fall back to another period
        check_year_month(int(month[:4]), int(month[5:]))
    check_branch(db, branch_id)
    ar = lang == "ar"
    req = ExportRequest(db=db, user=current_user, ar=ar, branch_id=branch_id, month=month, date_from=date_from, date_to=date_to)
    title, subtitle, sheet = finish_sheet(build_sheet(report_type, req), report_type, ar)
    if fmt == "pdf":
        data = build_pdf_report(title, subtitle, sheet.headers, sheet.rows, lang=lang)
        return Response(
            content=data,
            media_type="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=pharmacore_{report_type}.pdf"},
        )
    data = build_excel_report(excel_title(report_type, ar), sheet.headers, sheet.rows, lang=lang,
                              money_cols=sheet.money_cols, text_cols=sheet.text_cols)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=pharmacore_{report_type}.xlsx"},
    )
