"""Sales analytics, branch comparison, expiry by branch and the report exports."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, func
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.modules.finance.accounting import pct_change
from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import Branch, Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, SystemSetting, User
from app.core.permissions import can_see_profit, effective_roles, permissions_for
from app.modules.analytics.report_export import (
    ExportRequest,
    build_sheet,
    excel_title,
    finish_sheet,
    report_period,
)
from app.core.security import get_current_user, in_own_branch, require_capability, require_roles
from app.shared.services import D, build_excel_report, build_pdf_report, money_float

router = APIRouter()


@router.get("/api/reports/employee-sales")
def employee_sales_report(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("view_staff")),
):
    """Per-employee sales report: invoices, net sales, discounts and refunds for a period."""
    start, end = report_period(30, date_from, date_to)
    q = db.query(Sale).filter(
        Sale.created_at >= datetime.combine(start, datetime.min.time()),
        Sale.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
    )
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    if user_id:
        q = q.filter(Sale.cashier_id == user_id)
    sales = q.all()

    rows: dict = {}
    for s in sales:
        r = rows.setdefault(
            s.cashier_id,
            {"transactions": 0, "total": Decimal("0"), "discounts": Decimal("0"), "refunds_count": 0, "refunds_total": Decimal("0")},
        )
        if s.status == "completed":
            r["transactions"] += 1
            r["total"] += D(s.total_amount)
            r["discounts"] += D(s.discount_amount)
        elif s.status == "refunded":
            r["refunds_count"] += 1
            r["refunds_total"] += D(s.total_amount)

    # partial returns on invoices that are still open count as refunds too
    open_ids = {s.id: s.cashier_id for s in sales if s.status == "completed"}
    if open_ids:
        for ret in db.query(SaleReturn).filter(SaleReturn.sale_id.in_(list(open_ids))).all():
            r = rows[open_ids[ret.sale_id]]
            r["refunds_count"] += 1
            r["refunds_total"] += D(ret.refund_amount)

    # return invoices without an old sale count for the employee who made them
    loose = db.query(SaleReturn).filter(
        SaleReturn.sale_id.is_(None),
        SaleReturn.created_at >= datetime.combine(start, datetime.min.time()),
        SaleReturn.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()),
    )
    if branch_id:
        loose = loose.filter(SaleReturn.branch_id == branch_id)
    if user_id:
        loose = loose.filter(SaleReturn.user_id == user_id)
    for ret in loose.all():
        r = rows.setdefault(
            ret.user_id,
            {"transactions": 0, "total": Decimal("0"), "discounts": Decimal("0"), "refunds_count": 0, "refunds_total": Decimal("0")},
        )
        r["refunds_count"] += 1
        r["refunds_total"] += D(ret.refund_amount)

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
    return {
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "branch_id": branch_id,
        "employees": employees,
        "totals": {
            "transactions": sum(e["transactions"] for e in employees),
            "total": money_float(sum((D(e["total"]) for e in employees), Decimal("0"))),
            "discounts": money_float(sum((D(e["discounts"]) for e in employees), Decimal("0"))),
            "refunds_count": sum(e["refunds_count"] for e in employees),
            "refunds_total": money_float(sum((D(e["refunds_total"]) for e in employees), Decimal("0"))),
        },
    }


def _sales_totals(db: Session, start: datetime, end: datetime, branch_id: Optional[int]) -> dict:
    q = db.query(Sale).filter(Sale.status == "completed", Sale.created_at >= start, Sale.created_at < end)
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    # three columns, not whole Sale rows: hydrating every sale as an ORM object was the slow part (1.0 s for 150k rows)
    sales = q.with_entities(Sale.total_amount, Sale.tax_amount, Sale.total_cost).all()
    total = sum((D(s.total_amount) for s in sales), Decimal("0"))
    profit = sum((D(s.total_amount) - D(s.tax_amount) - D(s.total_cost) for s in sales), Decimal("0"))
    return {"sales": total, "profit": profit, "count": len(sales)}


class _Scope:
    """The sales an analytics report covers: completed sales, optionally of one branch and one date window."""

    def __init__(self, branch_id: Optional[int], start: Optional[datetime], end: Optional[datetime]):
        self.branch_id = branch_id
        self.start = start
        self.end = end

    def apply(self, q):
        """Narrow a query that already joins or selects from Sale."""
        q = q.filter(Sale.status == "completed")
        if self.start is not None:
            q = q.filter(Sale.created_at >= self.start, Sale.created_at < self.end)
        if self.branch_id:
            q = q.filter(Sale.branch_id == self.branch_id)
        return q


def _smallest_units(tpb_by_med: dict, medicine_id, box_qty, loose_qty) -> tuple[int, str]:
    """Units are counted in the smallest sellable unit: a tablet when the medicine can be split, otherwise a box.
    Loose sales (strip/tablet) are stored in tablets, box sales in boxes, so boxes are converted with tablets per box."""
    tpb = tpb_by_med.get(medicine_id, 1)
    if tpb > 1:
        return int(box_qty or 0) * tpb + int(loose_qty or 0), "tablet"
    return int(box_qty or 0) + int(loose_qty or 0), "box"


def _medicine_rows(db: Session, scope: _Scope) -> list[dict]:
    """Revenue, profit and units sold per medicine."""
    q = scope.apply(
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
    tpb_by_med = {
        mid: max(1, spb or 1) * max(1, tps or 1)
        for mid, spb, tps in db.query(Medicine.id, Medicine.strips_per_box, Medicine.tablets_per_strip).all()
    }
    rows = []
    for r in q.group_by(SaleItem.medicine_id, SaleItem.medicine_name_en, SaleItem.medicine_name_ar).all():
        units, unit_label = _smallest_units(tpb_by_med, r.medicine_id, r.box_qty, r.loose_qty)
        rows.append({
            "medicine_id": r.medicine_id,
            "name_en": r.medicine_name_en,
            "name_ar": r.medicine_name_ar,
            "units_sold": units,
            "unit": unit_label,
            "revenue": money_float(D(r.revenue or 0)),
            "profit": money_float(D(r.profit or 0)),
        })
    return rows


def _employee_performance(db: Session, scope: _Scope) -> list[dict]:
    q = scope.apply(
        db.query(
            User.full_name_en,
            User.full_name_ar,
            User.role,
            func.count(Sale.id).label("tx_count"),
            func.coalesce(func.sum(Sale.total_amount), 0.0).label("revenue"),
        )
        .join(Sale, Sale.cashier_id == User.id)
    )
    return [
        {
            "name_en": r.full_name_en,
            "name_ar": r.full_name_ar,
            "role": r.role,
            "transactions": int(r.tx_count or 0),
            "revenue": money_float(D(r.revenue or 0)),
        }
        for r in q.group_by(User.id).order_by(func.sum(Sale.total_amount).desc()).all()
    ]


def _category_breakdown(db: Session, scope: _Scope) -> list[dict]:
    q = scope.apply(
        db.query(
            Medicine.category,
            func.sum(SaleItem.line_total).label("revenue"),
            func.sum(
                case(
                    (func.coalesce(SaleItem.unit, "box") == "box",
                     SaleItem.quantity * func.coalesce(func.nullif(Medicine.strips_per_box, 0), 1) * func.coalesce(func.nullif(Medicine.tablets_per_strip, 0), 1)),
                    else_=SaleItem.quantity,
                )
            ).label("units"),
            func.sum(SaleItem.line_total - SaleItem.unit_cost * SaleItem.quantity).label("profit"),
        )
        .join(SaleItem, SaleItem.medicine_id == Medicine.id)
        .join(Sale, Sale.id == SaleItem.sale_id)
    )
    return [
        {
            "category": r.category,
            "revenue": money_float(D(r.revenue or 0)),
            "units": int(r.units or 0),
            "profit": money_float(D(r.profit or 0)),
        }
        for r in q.group_by(Medicine.category).order_by(func.sum(SaleItem.line_total).desc()).all()
    ]


def _period_comparison(db: Session, scope: _Scope, sales, d_start: date, d_end: date, total_sales: Decimal, total_profit: Decimal) -> dict:
    """The period block, the previous period of the same length, the change in percent and the daily series."""
    days = (d_end - d_start).days + 1
    prev = _sales_totals(db, scope.start - timedelta(days=days), scope.start, scope.branch_id)
    daily: dict[date, dict] = {d_start + timedelta(days=i): {"sales": Decimal("0"), "profit": Decimal("0"), "invoices": 0} for i in range(days)}
    for s in sales:
        row = daily.get(s.created_at.date())
        if row is not None:
            row["sales"] += D(s.total_amount)
            row["profit"] += D(s.total_amount) - D(s.tax_amount) - D(s.total_cost)
            row["invoices"] += 1
    prev_avg = prev["sales"] / D(prev["count"]) if prev["count"] else Decimal("0")
    cur_avg = total_sales / D(len(sales)) if sales else Decimal("0")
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
            "total_transactions": pct_change(D(len(sales)), D(prev["count"])),
            "avg_ticket": pct_change(cur_avg, prev_avg),
        },
        "daily": [
            {"date": d.isoformat(), "sales": money_float(v["sales"]), "profit": money_float(v["profit"]), "invoices": v["invoices"]}
            for d, v in daily.items()
        ],
    }


def _without_profit(result: dict) -> None:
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


@router.get("/api/reports/analytics")
def reports_analytics(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    all_time: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    """Sales analytics for a period, compared with the previous period of the same length, with a daily series.
    Without dates it covers the last ANALYTICS_DEFAULT_DAYS days (all-time scanned every sale: 1.6 s at 200k sales).
    `all_time=true` and no dates keeps the old all-time totals."""
    has_period = date_from is not None or date_to is not None or not all_time
    d_start = d_end = period_start = period_end = None
    if has_period:
        d_start, d_end = report_period(ANALYTICS_DEFAULT_DAYS, date_from, date_to)
        period_start = datetime.combine(d_start, datetime.min.time())
        period_end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    scope = _Scope(branch_id, period_start, period_end)

    # Only the columns the totals and the daily series need: loading whole Sale rows made
    # the all-time report hydrate every sale as an ORM object (seconds at 200k sales).
    sales = scope.apply(db.query(Sale)).with_entities(Sale.total_amount, Sale.tax_amount, Sale.total_cost, Sale.created_at).all()
    total_sales = sum((D(s.total_amount) for s in sales), Decimal("0"))
    total_profit = sum((D(s.total_amount) - D(s.tax_amount) - D(s.total_cost) for s in sales), Decimal("0"))

    med_rows = _medicine_rows(db, scope)
    result = {
        "summary": {
            "total_sales": money_float(total_sales),
            "total_profit": money_float(total_profit),
            "total_transactions": len(sales),
            "avg_ticket": money_float(total_sales / D(len(sales))) if sales else 0.0,
        },
        "most_sold": sorted(med_rows, key=lambda x: x["units_sold"], reverse=True)[:8],
        "least_sold": sorted(med_rows, key=lambda x: x["units_sold"])[:8],
        "highest_profit": sorted(med_rows, key=lambda x: x["profit"], reverse=True)[:8],
        "employee_performance": _employee_performance(db, scope),
        "category_breakdown": _category_breakdown(db, scope),
    }
    if has_period:
        result.update(_period_comparison(db, scope, sales, d_start, d_end, total_sales, total_profit))
    if not can_see_profit(current_user):
        _without_profit(result)
    return result


@router.get("/api/reports/branch-comparison")
def branch_comparison(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Sales, profit and invoices per branch for a period, with the change against the previous
    period of the same length. Owner only (it compares branches)."""
    d_start, d_end = report_period(30, date_from, date_to)
    days = (d_end - d_start).days + 1
    start = datetime.combine(d_start, datetime.min.time())
    end = datetime.combine(d_end + timedelta(days=1), datetime.min.time())
    prev_start = start - timedelta(days=days)

    def totals(lo: datetime, hi: datetime) -> dict:
        out: dict[int, dict] = {}
        for s_ in db.query(Sale).filter(Sale.status == "completed", Sale.created_at >= lo, Sale.created_at < hi).all():
            t = out.setdefault(s_.branch_id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
            t["sales"] += D(s_.total_amount)
            t["profit"] += D(s_.total_amount) - D(s_.tax_amount) - D(s_.total_cost)
            t["count"] += 1
        return out

    cur, prev = totals(start, end), totals(prev_start, start)
    show_profit = can_see_profit(current_user)
    rows = []
    for b in db.query(Branch).order_by(Branch.id).all():
        c = cur.get(b.id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
        p = prev.get(b.id, {"sales": Decimal("0"), "profit": Decimal("0"), "count": 0})
        row = {
            "branch_id": b.id,
            "name_en": b.name_en,
            "name_ar": b.name_ar,
            "total_sales": money_float(c["sales"]),
            "invoices": c["count"],
            "avg_ticket": money_float(c["sales"] / D(c["count"])) if c["count"] else 0.0,
            "previous_sales": money_float(p["sales"]),
            "sales_change_pct": pct_change(c["sales"], p["sales"]),
        }
        if show_profit:
            row["total_profit"] = money_float(c["profit"])
            row["margin_pct"] = float((c["profit"] / c["sales"] * D(100)).quantize(Decimal("0.1"))) if c["sales"] else 0.0
            row["profit_change_pct"] = pct_change(c["profit"], p["profit"])
        rows.append(row)
    total_sales = sum((D(r["total_sales"]) for r in rows), Decimal("0"))
    for r in rows:
        r["share_pct"] = float((D(r["total_sales"]) / total_sales * D(100)).quantize(Decimal("0.1"))) if total_sales else 0.0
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


@router.get("/api/reports/expiry-by-branch")
def expiry_by_branch(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Cost value of expired and soon-to-expire stock per branch. The window follows the
    near_expiry_days setting. Cost data, so owner and inventory manager only."""
    if not effective_roles(current_user) & {"admin", "inventory_manager"}:
        raise HTTPException(status_code=403, detail="Permission denied.")
    today = clock.today()
    row = db.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
    try:
        near_days = max(1, int(float(row.value))) if row and row.value not in (None, "") else 60
    except (TypeError, ValueError):
        near_days = 60
    zero = lambda: {"expired_value": Decimal("0"), "near_value": Decimal("0"), "expired_batches": 0, "near_batches": 0}  # noqa: E731
    per: dict[int, dict] = {}
    batches = (
        db.query(MedicineBatch)
        .filter(MedicineBatch.quantity > 0, MedicineBatch.expiry_date <= today + timedelta(days=near_days))
        .all()
    )
    for b in batches:
        t = per.setdefault(b.branch_id, zero())
        v = D(b.quantity) * D(b.purchase_price)
        if b.expiry_date <= today:
            t["expired_value"] += v
            t["expired_batches"] += 1
        else:
            t["near_value"] += v
            t["near_batches"] += 1
    rows = []
    for br in db.query(Branch).order_by(Branch.id).all():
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



def _check_export_access(report_type: str, user: User) -> None:
    if report_type == "notifications":
        pass  # the log is scoped per user (role, branch, muted types) by visible_notifications
    elif report_type == "attendance":
        # the payroll sheet follows the attendance report's own permission (owner, shift manager, overrides)
        if not permissions_for(user).get("view_staff"):
            raise HTTPException(status_code=403, detail="Permission denied. Required permission: view_staff")
    elif not effective_roles(user) & {"admin", "pharmacist", "inventory_manager"}:
        raise HTTPException(status_code=403, detail="Permission denied.")
    if report_type in ("financial", "daily_profit") and not can_see_profit(user):
        raise HTTPException(status_code=403, detail="This report is for the owner only.")
    if report_type == "payables_aging" and not effective_roles(user) & {"admin"}:  # owner-only: supplier money
        raise HTTPException(status_code=403, detail="Permission denied.")


@router.get("/api/reports/export")
def export_report(
    report_type: str = Query(pattern="^(sales|inventory|low_stock|expired|financial|suppliers|purchases|attendance|daily_profit|payables_aging|notifications)$"),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    branch_id: Optional[int] = Query(default=None),
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    _check_export_access(report_type, current_user)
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
