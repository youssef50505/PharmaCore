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


def net_figures(rows: list[dict]) -> dict:
    """Sales (gross, with tax), profit and invoice count from accounting rows. A refund counts negative on the day
    it was made; the sale keeps counting on its sale day (docs/accounting-rules.md)."""
    t = acct_totals(rows)
    # invoices: sales made, minus invoices refunded in full (a partial return does not cancel the invoice)
    cancelled = sum(r["count"] for r in rows if r["sign"] < 0 and r.get("whole"))
    return {"sales": t["sales_total"] - t["refund_total"], "profit": t["revenue"] - t["cogs"], "count": t["invoices"] - cancelled}


def sales_totals(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    return net_figures(sale_effects(db, start, end, branch_id))


def smallest_units(tpb_by_med: dict, medicine_id, box_qty, loose_qty) -> tuple[int, str]:
    """Units are counted in the smallest sellable unit: a tablet when the medicine can be split, otherwise a box.
    Loose sales (strip/tablet) are stored in tablets, box sales in boxes, so boxes are converted with tablets per box."""
    tpb = tpb_by_med.get(medicine_id, 1)
    if tpb > 1:
        return int(box_qty or 0) * tpb + int(loose_qty or 0), "tablet"
    return int(box_qty or 0) + int(loose_qty or 0), "box"


def _refund_window(scope: _Scope) -> tuple[datetime, datetime]:
    """The scope's window, unbounded when either side is open."""
    return scope.start or datetime(1970, 1, 1), scope.end or datetime(2100, 1, 1)


def _refunded_invoice_items(db: Session, scope: _Scope, lo: datetime, hi: datetime) -> list[dict]:
    """Whole-invoice refunds whose refund day falls in the window: the invoice's own lines come back off, at cost."""
    out: list[dict] = []
    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery()
    )
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    q = (
        db.query(SaleItem.medicine_id, SaleItem.medicine_name_en, SaleItem.medicine_name_ar, SaleItem.unit,
                 SaleItem.quantity, SaleItem.line_total, SaleItem.unit_cost)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded", day >= lo, day < hi)
        .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists())
    )
    if scope.branch_id:
        q = q.filter(Sale.branch_id == scope.branch_id)
    for mid, en, ar, unit, qty, line, cost in q.all():
        out.append({"medicine_id": mid, "name_en": en, "name_ar": ar, "unit": unit or "box", "qty": int(qty or 0),
                    "revenue": D(line or 0), "cost": D(cost or 0) * D(qty or 0)})
    return out


def _returned_items(db: Session, scope: _Scope, lo: datetime, hi: datetime) -> list[dict]:
    """Returns in the window, each converted to the smallest sellable unit it takes back (see the unit rules below)."""
    rq = (
        db.query(SaleItem.id, SaleReturnItem.medicine_id, SaleReturnItem.unit, SaleReturnItem.quantity,
                 SaleReturnItem.amount, SaleItem.unit_cost, SaleItem.medicine_name_en, SaleItem.medicine_name_ar,
                 SaleItem.unit)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .outerjoin(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    )
    if scope.branch_id:
        rq = rq.filter(SaleReturn.branch_id == scope.branch_id)
    ret_rows = rq.all()
    ret_ids = sorted({r[1] for r in ret_rows if r[1] is not None})
    meds: dict = {}
    for i in range(0, len(ret_ids), 500):  # only the refunded medicines, not the whole catalog
        meds.update({m.id: m for m in db.query(Medicine).filter(Medicine.id.in_(ret_ids[i:i + 500])).all()})
    line_ids = sorted({r[0] for r in ret_rows if r[0] is not None})
    lines: dict = {}
    for i in range(0, len(line_ids), 500):  # the sale lines that were returned against, for their own pack
        lines.update({l.id: l for l in db.query(SaleItem).filter(SaleItem.id.in_(line_ids[i:i + 500])).all()})
    out: list[dict] = []
    for line_id, mid, unit, qty, amount, unit_cost, en, ar, line_unit in ret_rows:
        med = meds.get(mid)
        if unit_cost is None:  # not tied to an invoice line: the medicine's purchase price per box
            per = unit_cost_share(med.purchase_price or 0, "box", med, unit) if med else Decimal("0")
            cost = per * D(qty or 0)
        else:
            # a strip or tablet off a box line costs its share of the box the line was sold under, not the whole
            # box and not today's pack if the catalogue was corrected since
            cost = unit_cost_share(unit_cost, line_unit, med, unit, line=lines.get(line_id)) * D(qty or 0)
        # A sale line is stored in boxes or, when it was sold by strip or tablet, in tablets (the till converts it).
        # A return keeps the unit the customer handed back, so one strip comes back as quantity 1 in strips: counted
        # as one loose unit it would take a single tablet off the units sold instead of the ten in the strip.
        ret_unit = (unit or "box").lower()
        if ret_unit == "box":
            basis_qty, basis_unit = int(qty or 0), "box"
        else:
            if ret_unit == "strip":
                # the strip's own tablets come off the units sold: from the pack the line was sold under when it
                # records one, and from the medicine only for a line written before migration 0066
                line_tps = int(getattr(lines.get(line_id), "tablets_per_strip", 0) or 0)
                per_unit = line_tps if line_tps > 0 else max(1, med.tablets_per_strip or 1) if med is not None else 1
            else:
                per_unit = 1
            basis_qty, basis_unit = int(qty or 0) * per_unit, "tablet"
        out.append({"medicine_id": mid, "name_en": en or (med.name_en if med else ""), "name_ar": ar or (med.name_ar if med else ""),
                    "unit": basis_unit, "qty": basis_qty, "revenue": D(amount or 0), "cost": cost})
    return out


def _refund_adjustments(db: Session, scope: _Scope) -> list[dict]:
    """What refunds take back, per medicine, on the refund day inside the scope window (sales, items and cost).
    Same days as accounting.sale_effects: an invoice refunded in full on its first REFUND movement (or its sale
    day), an invoice with returns per return."""
    lo, hi = _refund_window(scope)
    return _refunded_invoice_items(db, scope, lo, hi) + _returned_items(db, scope, lo, hi)




def _medicine_totals(db: Session, scope: _Scope) -> dict:
    """medicine_id -> {name_en, name_ar, box_qty, loose_qty, revenue, profit}: sold in the window minus refunds
    made in the window. The sold part is one grouped query; refunds are few and handled in Python."""
    q = scope.apply_sold(
        db.query(
            SaleItem.medicine_id,
            SaleItem.medicine_name_en,
            SaleItem.medicine_name_ar,
            func.sum(case((func.coalesce(SaleItem.unit, "box") == "box", SaleItem.quantity), else_=0)).label("box_qty"),
            func.sum(case((func.coalesce(SaleItem.unit, "box") == "box", 0), else_=SaleItem.quantity)).label("loose_qty"),
            func.sum(SaleItem.line_total).label("revenue"),
            func.sum(SaleItem.line_total - SaleItem.unit_cost * SaleItem.quantity).label("profit"),
        )
        .join(Sale, Sale.id == SaleItem.sale_id)
    )
    out: dict = {}
    for r in q.group_by(SaleItem.medicine_id, SaleItem.medicine_name_en, SaleItem.medicine_name_ar).all():
        t = out.setdefault(r.medicine_id, {"name_en": r.medicine_name_en, "name_ar": r.medicine_name_ar,
                                           "box_qty": 0, "loose_qty": 0, "revenue": Decimal("0"), "profit": Decimal("0")})
        t["box_qty"] += int(r.box_qty or 0)
        t["loose_qty"] += int(r.loose_qty or 0)
        t["revenue"] += D(r.revenue or 0)
        t["profit"] += D(r.profit or 0)
    for a in _refund_adjustments(db, scope):
        t = out.setdefault(a["medicine_id"], {"name_en": a["name_en"], "name_ar": a["name_ar"],
                                              "box_qty": 0, "loose_qty": 0, "revenue": Decimal("0"), "profit": Decimal("0")})
        t["box_qty" if a["unit"] == "box" else "loose_qty"] -= a["qty"]
        t["revenue"] -= a["revenue"]
        t["profit"] -= a["revenue"] - a["cost"]
    return out


def _tablets_per_box(db: Session, medicine_ids=None) -> dict:
    """Tablets in a box per medicine. With medicine_ids only those rows are read (a pharmacy with 100k medicines
    sells a few thousand in a period); a medicine not in the result counts as 1 in smallest_units."""
    q = db.query(Medicine.id, Medicine.strips_per_box, Medicine.tablets_per_strip)
    if medicine_ids is None:
        rows = q.all()
    else:
        ids = [i for i in medicine_ids if i is not None]
        rows = []
        for i in range(0, len(ids), 500):  # stay under the SQL parameter limit
            rows.extend(q.filter(Medicine.id.in_(ids[i:i + 500])).all())
    return {mid: max(1, spb or 1) * max(1, tps or 1) for mid, spb, tps in rows}


def medicine_rows(db: Session, scope: _Scope) -> list[dict]:
    """Revenue, profit and units sold per medicine, net of refunds on the refund day."""
    totals_by_med = _medicine_totals(db, scope)
    tpb_by_med = _tablets_per_box(db, list(totals_by_med))
    rows = []
    for mid, t in totals_by_med.items():
        units, unit_label = smallest_units(tpb_by_med, mid, t["box_qty"], t["loose_qty"])
        rows.append({
            "medicine_id": mid,
            "name_en": t["name_en"],
            "name_ar": t["name_ar"],
            "units_sold": units,
            "unit": unit_label,
            "revenue": money_float(t["revenue"]),
            "profit": money_float(t["profit"]),
        })
    return rows


def medicine_leaders(db: Session, scope: _Scope, n: int = 8) -> tuple[list, list, list]:
    """Most sold, least sold and highest profit medicines (n each): the same rows as medicine_rows."""
    rows = medicine_rows(db, scope)
    most = sorted(rows, key=lambda r: r["units_sold"], reverse=True)[:n]
    least = sorted(rows, key=lambda r: r["units_sold"])[:n]
    highest = sorted(rows, key=lambda r: round(r["profit"], 2), reverse=True)[:n]
    return most, least, highest


def employee_performance(db: Session, scope: _Scope) -> list[dict]:
    """Sales per cashier, net of refunds taken off the cashier who made the sale (accounting.cashier_effects)."""
    eff = cashier_effects(db, scope.start or datetime(1970, 1, 1), scope.end or datetime(2100, 1, 1), scope.branch_id)
    users = {u.id: u for u in db.query(User).filter(User.id.in_(list(eff) or [0])).all()}
    rows = [
        {
            "name_en": users[cid].full_name_en,
            "name_ar": users[cid].full_name_ar,
            "role": users[cid].role,
            "transactions": max(0, v["count"]),
            "revenue": money_float(v["total"]),
        }
        for cid, v in eff.items() if cid in users
    ]
    return sorted(rows, key=lambda r: r["revenue"], reverse=True)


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


def _employee_row(rows: dict, cashier_id) -> dict:
    """The running totals for one employee, created on first sight."""
    return rows.setdefault(cashier_id, {"transactions": 0, "total": Decimal("0"), "discounts": Decimal("0"),
                                        "refunds_count": 0, "refunds_total": Decimal("0")})


def _collect_sales(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int], rows: dict) -> None:
    """Completed invoices in the window: count, total and discounts per cashier."""
    q = db.query(Sale).filter(Sale.created_at >= lo, Sale.created_at < hi)
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    if user_id:
        q = q.filter(Sale.cashier_id == user_id)
    # columns only (whole Sale objects were the cost at 50k+ invoices a month)
    sales = q.with_entities(Sale.id, Sale.cashier_id, Sale.status, Sale.total_amount, Sale.discount_amount).all()

    for s in sales:
        r = _employee_row(rows, s.cashier_id)
        if s.status == "completed":
            r["transactions"] += 1
            r["total"] += D(s.total_amount)
            r["discounts"] += D(s.discount_amount)


def _collect_whole_invoice_refunds(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int], rows: dict) -> None:
    """Whole-invoice refunds, counted on the refund day and credited to the cashier who made the sale."""
    # Refunds count on the refund day, not the invoice day (docs/accounting-rules.md), credited to the cashier
    # who made the sale. A whole-invoice refund counts once on the day the refund happened (its REFUND stock
    # movement, falling back to the invoice day for old rows); an invoice settled through returns is booked per
    # return on each return's day instead. Same keying as finance.accounting.
    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND")
        .group_by(StockMovement.reference_id)
        .subquery()
    )
    whole_q = (
        db.query(Sale.cashier_id, Sale.total_amount)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded",
                func.coalesce(first_refund.c.at, Sale.created_at) >= lo,
                func.coalesce(first_refund.c.at, Sale.created_at) < hi)
        # an invoice settled through returns is booked per return below (refund day = the day of each return)
        .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists())
    )
    if branch_id:
        whole_q = whole_q.filter(Sale.branch_id == branch_id)
    if user_id:
        whole_q = whole_q.filter(Sale.cashier_id == user_id)
    for cid, total in whole_q.all():
        r = _employee_row(rows, cid)
        r["refunds_count"] += 1
        r["refunds_total"] += D(total)


def _collect_return_refunds(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int], rows: dict) -> None:
    """An invoice settled through returns, booked per return on each return's day."""
    ret_q = (
        db.query(Sale.cashier_id, SaleReturn.refund_amount)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    )
    if branch_id:
        ret_q = ret_q.filter(Sale.branch_id == branch_id)
    if user_id:
        ret_q = ret_q.filter(Sale.cashier_id == user_id)
    for cid, refund_amount in ret_q.all():
        r = _employee_row(rows, cid)
        r["refunds_count"] += 1
        r["refunds_total"] += D(refund_amount)


def _collect_loose_returns(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int], rows: dict) -> None:
    """Return invoices with no original sale, counted for the employee who made them."""
    # return invoices without an old sale count for the employee who made them
    loose = db.query(SaleReturn).filter(
        SaleReturn.sale_id.is_(None),
        SaleReturn.created_at >= lo,
        SaleReturn.created_at < hi,
    )
    if branch_id:
        loose = loose.filter(SaleReturn.branch_id == branch_id)
    if user_id:
        loose = loose.filter(SaleReturn.user_id == user_id)
    for ret in loose.all():
        r = _employee_row(rows, ret.user_id)
        r["refunds_count"] += 1
        r["refunds_total"] += D(ret.refund_amount)


def _employee_rows(db: Session, rows: dict) -> list[dict]:
    """One row per employee with the figures the report shows, biggest total first."""
    users = {u.id: u for u in db.query(User).options(joinedload(User.branch)).filter(User.id.in_(rows.keys())).all()} if rows else {}
    employees = []
    for uid, r in rows.items():
        u = users.get(uid)
        employees.append(
            {
                "user_id": uid,
                "name_en": u.full_name_en if u else "",
                "name_ar": u.full_name_ar if u else "",
                "role": u.role if u else "",
                "branch_name_en": u.branch.name_en if u and u.branch else "",
                "branch_name_ar": u.branch.name_ar if u and u.branch else "",
                "transactions": r["transactions"],
                "total": money_float(r["total"]),
                "discounts": money_float(r["discounts"]),
                "refunds_count": r["refunds_count"],
                "refunds_total": money_float(r["refunds_total"]),
                "avg_ticket": money_float(r["total"] / D(r["transactions"])) if r["transactions"] else 0.0,
            }
        )
    employees.sort(key=lambda e: e["total"], reverse=True)
    return employees


def _employee_bucket(rows: dict, cashier_id) -> dict:
    """The per-employee running totals, created on first sight of that employee."""
    return rows.setdefault(
        cashier_id,
        {"transactions": 0, "total": Decimal("0"), "discounts": Decimal("0"), "refunds_count": 0, "refunds_total": Decimal("0")},
    )


def _completed_sales_buckets(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int]) -> dict:
    """Completed invoices in the window, counted per cashier."""
    q = db.query(Sale).filter(Sale.created_at >= lo, Sale.created_at < hi)
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    if user_id:
        q = q.filter(Sale.cashier_id == user_id)
    # columns only (whole Sale objects were the cost at 50k+ invoices a month)
    sales = q.with_entities(Sale.id, Sale.cashier_id, Sale.status, Sale.total_amount, Sale.discount_amount).all()

    rows: dict = {}
    for s in sales:
        r = _employee_bucket(rows, s.cashier_id)
        if s.status == "completed":
            r["transactions"] += 1
            r["total"] += D(s.total_amount)
            r["discounts"] += D(s.discount_amount)
    return rows


def _add_whole_invoice_refunds(db: Session, rows: dict, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int]) -> None:
    """Refunds count on the refund day, not the invoice day (docs/accounting-rules.md), credited to the cashier
    who made the sale. A whole-invoice refund counts once on the day the refund happened (its REFUND stock
    movement, falling back to the invoice day for old rows); an invoice settled through returns is booked per
    return on each return's day instead. Same keying as finance.accounting."""
    first_refund = (
        db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
        .filter(StockMovement.reference_type == "REFUND")
        .group_by(StockMovement.reference_id)
        .subquery()
    )
    whole_q = (
        db.query(Sale.cashier_id, Sale.total_amount)
        .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
        .filter(Sale.status == "refunded",
                func.coalesce(first_refund.c.at, Sale.created_at) >= lo,
                func.coalesce(first_refund.c.at, Sale.created_at) < hi)
        # an invoice settled through returns is booked per return below (refund day = the day of each return)
        .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists())
    )
    if branch_id:
        whole_q = whole_q.filter(Sale.branch_id == branch_id)
    if user_id:
        whole_q = whole_q.filter(Sale.cashier_id == user_id)
    for cid, total in whole_q.all():
        r = _employee_bucket(rows, cid)
        r["refunds_count"] += 1
        r["refunds_total"] += D(total)


def _add_return_refunds(db: Session, rows: dict, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int]) -> None:
    """Partial returns in the window, credited to the cashier of the original sale."""
    ret_q = (
        db.query(Sale.cashier_id, SaleReturn.refund_amount)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi)
    )
    if branch_id:
        ret_q = ret_q.filter(Sale.branch_id == branch_id)
    if user_id:
        ret_q = ret_q.filter(Sale.cashier_id == user_id)
    for cid, refund_amount in ret_q.all():
        r = _employee_bucket(rows, cid)
        r["refunds_count"] += 1
        r["refunds_total"] += D(refund_amount)


def _add_loose_return_invoices(db: Session, rows: dict, lo: datetime, hi: datetime, branch_id: Optional[int], user_id: Optional[int]) -> None:
    """Return invoices without an old sale count for the employee who made them."""
    loose = db.query(SaleReturn).filter(
        SaleReturn.sale_id.is_(None),
        SaleReturn.created_at >= lo,
        SaleReturn.created_at < hi,
    )
    if branch_id:
        loose = loose.filter(SaleReturn.branch_id == branch_id)
    if user_id:
        loose = loose.filter(SaleReturn.user_id == user_id)
    for ret in loose.all():
        r = _employee_bucket(rows, ret.user_id)
        r["refunds_count"] += 1
        r["refunds_total"] += D(ret.refund_amount)


def _employee_entries(db: Session, rows: dict) -> list[dict]:
    """One row per employee who has sales or refunds, highest total first."""
    users = {u.id: u for u in db.query(User).options(joinedload(User.branch)).filter(User.id.in_(rows.keys())).all()} if rows else {}
    employees = []
    for uid, r in rows.items():
        u = users.get(uid)
        employees.append(
            {
                "user_id": uid,
                "name_en": u.full_name_en if u else "",
                "name_ar": u.full_name_ar if u else "",
                "role": u.role if u else "",
                "branch_name_en": u.branch.name_en if u and u.branch else "",
                "branch_name_ar": u.branch.name_ar if u and u.branch else "",
                "transactions": r["transactions"],
                "total": money_float(r["total"]),
                "discounts": money_float(r["discounts"]),
                "refunds_count": r["refunds_count"],
                "refunds_total": money_float(r["refunds_total"]),
                "avg_ticket": money_float(r["total"] / D(r["transactions"])) if r["transactions"] else 0.0,
            }
        )
    employees.sort(key=lambda e: e["total"], reverse=True)
    return employees


def _employee_totals(employees: list[dict]) -> dict:
    """Column totals over the employee rows."""
    return {
        "transactions": sum(e["transactions"] for e in employees),
        "total": money_float(sum((D(e["total"]) for e in employees), Decimal("0"))),
        "discounts": money_float(sum((D(e["discounts"]) for e in employees), Decimal("0"))),
        "refunds_count": sum(e["refunds_count"] for e in employees),
        "refunds_total": money_float(sum((D(e["refunds_total"]) for e in employees), Decimal("0"))),
    }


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
def _net_of_tax(total, tax) -> Decimal:
    """Revenue without the tax the shop only collects."""
    return D(total or 0) - D(tax or 0)


def _customer_book(books: dict, customer_id) -> dict:
    """The per-customer running totals, created on first sight of that customer."""
    return books.setdefault(customer_id, {"customer_id": customer_id, "invoices": 0, "refunded_invoices": 0,
                                          "revenue": Decimal("0"), "last_purchase": None})


def _customer_sale_books(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """Invoices sold in the window, per customer: count, revenue net of tax and the last purchase."""
    books: dict = {}
    q = (db.query(Sale.customer_id, func.count(Sale.id), func.sum(Sale.total_amount), func.sum(Sale.tax_amount),
                  func.max(Sale.created_at))
         .filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    for cid, n, total, tax, last in q.group_by(Sale.customer_id).all():
        b = _customer_book(books, cid)
        b["invoices"] += int(n or 0)
        b["revenue"] += _net_of_tax(total, tax)
        b["last_purchase"] = last
    return books


def _subtract_whole_invoice_refunds(db: Session, books: dict, lo: datetime, hi: datetime, branch_id: Optional[int]) -> None:
    """Invoices refunded in full in the window: the whole invoice comes back off that customer's revenue."""
    first_refund = (db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
                    .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery())
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    rq = (db.query(Sale.customer_id, Sale.total_amount, Sale.tax_amount, Sale.created_at)
          .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
          .filter(Sale.status == "refunded", day >= lo, day < hi)
          .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists()))
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    for cid, total, tax, sold_at in rq.all():
        b = _customer_book(books, cid)
        # The revenue follows the refund day (that is when the money went back), but the invoice COUNT counts
        # invoices sold in the window: subtracting one sold before it is how a customer read -1 invoices and the
        # period total dropped below the invoices actually sold (issue #1195).
        if lo <= sold_at < hi:
            b["refunded_invoices"] += 1
        b["revenue"] -= _net_of_tax(total, tax)


def _subtract_return_refunds(db: Session, books: dict, lo: datetime, hi: datetime, branch_id: Optional[int]) -> None:
    """A return on an invoice: what went back out, minus the returned share of the tax."""
    sq = (db.query(Sale.customer_id, SaleReturn.refund_amount, Sale.total_amount, Sale.tax_amount)
          .join(Sale, Sale.id == SaleReturn.sale_id)
          .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi))
    if branch_id:
        sq = sq.filter(SaleReturn.branch_id == branch_id)
    for cid, amount, total, tax in sq.all():
        returned_tax = D(tax or 0) * D(amount or 0) / D(total) if D(total or 0) > 0 else Decimal("0")
        _customer_book(books, cid)["revenue"] -= D(amount or 0) - returned_tax


def _customer_rows(db: Session, books: dict) -> list[dict]:
    """One row per customer with a sale or a refund, walk-ins as their own row, highest revenue first."""
    ids = [c for c in books if c is not None]
    customers = {}
    for i in range(0, len(ids), 500):
        customers.update({c.id: c for c in db.query(Customer).filter(Customer.id.in_(ids[i:i + 500])).all()})
    rows = []
    for cid, b in books.items():
        c = customers.get(cid)
        rows.append({
            "customer_id": cid,
            "name_en": c.name_en if c else "Walk-in",
            "name_ar": (c.name_ar or c.name_en) if c else "بدون عميل",
            "phone": c.phone if c else "",
            "invoices": b["invoices"] - b["refunded_invoices"],  # an invoice refunded in full is not a sale any more
            "revenue": money_float(b["revenue"]),
            "debt_balance": money_float(D(c.debt_balance)) if c else 0.0,
            "last_purchase": b["last_purchase"].isoformat() if b["last_purchase"] else None,
        })
    rows.sort(key=lambda r: (-D(r["revenue"]), r["customer_id"] or 0))
    return rows


def _customer_totals(rows: list[dict], books: dict) -> dict:
    """Column totals over the customer rows."""
    return {"customers": len([r for r in rows if r["customer_id"] is not None]),
            "invoices": sum(r["invoices"] for r in rows),  # same rule as the ledger: a fully refunded invoice is not counted
            "refunded_invoices": sum(b["refunded_invoices"] for b in books.values()),
            "revenue": money_float(sum((D(r["revenue"]) for r in rows), Decimal("0")))}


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




def _supplier_book(books: dict, supplier_id) -> dict:
    """The per-supplier running totals, created on first sight of that supplier."""
    return books.setdefault(supplier_id, {"supplier_id": supplier_id, "orders": 0, "purchased": Decimal("0"), "paid": Decimal("0")})


def _supplier_books(db: Session, d_start: date, d_end: date, lo: datetime, hi: datetime) -> dict:
    """What each supplier sold us and was paid in the period, on the supplier statement's basis."""
    from app.modules.purchasing.purchases_service import po_owed_value

    books: dict = {}
    # purchased: only goods actually received (a pending or cancelled order buys nothing), valued the way the
    # statement values it, on the day the order was placed
    for po in (db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items))
               .filter(PurchaseOrder.status.in_(("received", "partial"))).all()):
        day = po.order_date or (po.created_at.date() if po.created_at else None)
        if day is None or day < d_start or day > d_end:
            continue
        b = _supplier_book(books, po.supplier_id)
        b["orders"] += 1
        b["purchased"] += po_owed_value(po)

    for amount, sid in (db.query(SupplierPayment.amount, SupplierPayment.supplier_id)
                        .filter(SupplierPayment.paid_at >= lo, SupplierPayment.paid_at < hi).all()):
        _supplier_book(books, sid)["paid"] += D(amount or 0)
    return books


def _supplier_rows(db: Session, books: dict) -> list[dict]:
    """One row per supplier with a purchase or a payment, largest purchased first, with its balance now."""
    ids = list(books)
    sups: dict = {}
    for i in range(0, len(ids), 500):
        sups.update({s.id: s for s in db.query(Supplier).filter(Supplier.id.in_(ids[i:i + 500])).all()})
    rows = []
    for sid, b in books.items():
        s = sups.get(sid)
        rows.append({
            "supplier_id": sid,
            "name_en": s.name_en if s else "",
            "name_ar": (s.name_ar or s.name_en) if s else "",
            "orders": b["orders"],
            "purchased": money_float(b["purchased"]),
            "paid": money_float(b["paid"]),
            "net_movement": money_float(b["purchased"] - b["paid"]),
            "balance_due": money_float(D(s.balance_due)) if s else 0.0,
        })
    rows.sort(key=lambda r: (-D(r["purchased"]), r["supplier_id"]))
    return rows


def _supplier_totals(rows: list[dict]) -> dict:
    """Column totals over the supplier rows."""
    return {"suppliers": len(rows), "orders": sum(r["orders"] for r in rows),
            "purchased": money_float(sum((D(r["purchased"]) for r in rows), Decimal("0"))),
            "paid": money_float(sum((D(r["paid"]) for r in rows), Decimal("0"))),
            "balance_due": money_float(sum((D(r["balance_due"]) for r in rows), Decimal("0")))}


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




def expiry_by_branch(db: Session, current_user: User):
    if not effective_roles(current_user) & {"admin", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    today = clock.today()
    near_days = _near_expiry_days(db)
    zero = lambda: {"expired_value": Decimal("0"), "near_value": Decimal("0"), "expired_batches": 0, "near_batches": 0}  # noqa: E731
    per: dict[int, dict] = {}
    # loose tablets of an opened box are stock at risk too (same rule as _expiry_cost): pro-rata share of a box
    batches = (
        db.query(MedicineBatch.branch_id, MedicineBatch.quantity, MedicineBatch.loose_units,
                 MedicineBatch.purchase_price, MedicineBatch.expiry_date,
                 Medicine.strips_per_box, Medicine.tablets_per_strip)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
                MedicineBatch.expiry_date <= today + timedelta(days=near_days))
        .all()
    )
    for b in batches:
        t = per.setdefault(b.branch_id, zero())
        tpb = D(max(1, b.strips_per_box or 1) * max(1, b.tablets_per_strip or 1))
        v = (D(b.quantity) + D(b.loose_units) / tpb) * D(b.purchase_price)
        if b.expiry_date <= today:
            t["expired_value"] += v
            t["expired_batches"] += 1
        else:
            t["near_value"] += v
            t["near_batches"] += 1
    rows = []
    for br in db.query(Branch).filter(~Branch.code.like("~deleted~%")).order_by(Branch.id).all():
        if not in_own_branch(current_user, br.id):
            continue  # an inventory manager sees his own branch only; the owner sees all
        t = per.get(br.id, zero())
        rows.append({
            "branch_id": br.id, "name_en": br.name_en, "name_ar": br.name_ar,
            "expired_value": money_float(t["expired_value"]), "near_value": money_float(t["near_value"]),
            "total_at_risk": money_float(t["expired_value"] + t["near_value"]),
            "expired_batches": t["expired_batches"], "near_batches": t["near_batches"],
        })
    rows.sort(key=lambda r: r["total_at_risk"], reverse=True)
    return {
        "near_expiry_days": near_days,
        "branches": rows,
        "totals": {
            "expired_value": money_float(sum((D(r["expired_value"]) for r in rows), Decimal("0"))),
            "near_value": money_float(sum((D(r["near_value"]) for r in rows), Decimal("0"))),
            "total_at_risk": money_float(sum((D(r["total_at_risk"]) for r in rows), Decimal("0"))),
        },
    }


def _near_expiry_days(db: Session) -> int:
    """The owner's near_expiry_days setting (default 60): the window the alerts and both expiry reports use."""
    row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
    try:
        return max(1, int(float(row.value))) if row and row.value not in (None, "") else 60
    except (TypeError, ValueError):
        return 60


def _expiry_action_row(batch: MedicineBatch, medicine: Medicine, branch: Branch, today: date) -> dict:
    """One batch as the pharmacist sees it: sellable units, what it would still bring in, and its bucket.
    Cost and margin never appear here (they stay in expiry_by_branch, which keeps its own permissions)."""
    tpb = max(1, medicine.strips_per_box or 1) * max(1, medicine.tablets_per_strip or 1)
    loose = int(batch.loose_units or 0)
    boxes = int(batch.quantity or 0)
    # what the batch would still bring in: boxes at the shelf price, loose tablets as their share of a box
    sell_price = D(medicine.selling_price or 0)
    sale_value = D(boxes) * sell_price + (D(loose) / D(tpb)) * sell_price
    days_left = (batch.expiry_date - today).days
    bucket = "expired" if days_left <= 0 else ("within_30" if days_left <= 30 else "within_window")
    return {
        "batch_id": batch.id,
        "medicine_id": medicine.id,
        "name_en": medicine.name_en,
        "name_ar": medicine.name_ar,
        "branch_id": branch.id,
        "branch_name_en": branch.name_en,
        "branch_name_ar": branch.name_ar,
        "batch_number": batch.batch_number,
        "expiry_date": batch.expiry_date.isoformat(),
        "days_left": days_left,
        "quantity": boxes,
        "loose_units": loose,
        "tablets_per_box": tpb,
        "sale_value": money_float(sale_value),
        "supplier_name_en": batch.supplier.name_en if getattr(batch, "supplier", None) else None,
        "supplier_name_ar": batch.supplier.name_ar if getattr(batch, "supplier", None) else None,
        "purchase_order_id": batch.purchase_order_id,
        "returnable": batch.purchase_order_id is not None,
        "bucket": bucket,
    }


def _expiry_action_totals(rows: list[dict]) -> dict:
    """Batch count and at-risk value, overall and per bucket."""
    return {
        "batches": len(rows),
        "sale_value": money_float(sum((D(r["sale_value"]) for r in rows), Decimal("0"))),
        "by_bucket": [
            {
                "bucket": key,
                "batches": sum(1 for r in rows if r["bucket"] == key),
                "sale_value": money_float(sum((D(r["sale_value"]) for r in rows if r["bucket"] == key), Decimal("0"))),
            }
            for key in ("expired", "within_30", "within_window")
        ],
    }


def expiry_action_report(db: Session, current_user: User, branch_id: Optional[int] = None):
    """Every batch a pharmacist has to do something about, in a branch he is allowed to see.

    The per-branch expiry totals answer "how much is at risk"; this answers "which batch, on which shelf, and
    what do I do with it": the quantity in sellable units (boxes plus the loose tablets of an opened box), what
    it would still sell for, the supplier and whether the batch came in on a purchase order (so a return is
    possible), and a bucket. Cost and margin never appear here - that stays with the owner and the stock
    manager in expiry_by_branch, which keeps its own permissions.
    """
    if not effective_roles(current_user) & {"admin", "pharmacist", "inventory_manager"}:
        raise ApiError(403, "report_forbidden", "Permission denied.")
    check_branch(db, branch_id)
    today = clock.today()
    near_days = _near_expiry_days(db)
    q = (
        db.query(MedicineBatch, Medicine, Branch)
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .join(Branch, Branch.id == MedicineBatch.branch_id)
        .filter(or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
                MedicineBatch.expiry_date <= today + timedelta(days=near_days))
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    rows = []
    for batch, medicine, branch in q.order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc()).all():
        if not in_own_branch(current_user, branch.id):
            continue  # a pharmacist sees his own branch only; the owner sees every branch
        rows.append(_expiry_action_row(batch, medicine, branch, today))
    return {"today": today.isoformat(), "near_expiry_days": near_days, "rows": rows, "totals": _expiry_action_totals(rows)}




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
