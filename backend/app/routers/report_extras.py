"""Monthly profit and loss (owner only) and the top / slow moving products report.

Both are read only: they never write and never touch the medicines data. Money is Decimal; floats appear only in the output.
Profit and loss follows the same accrual view as the finance page: revenue of completed sales, minus the cost of goods
sold when they were sold, minus operating expenses of the month (supplier payments are not deducted twice)."""
import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..monthcheck import check_year_month
from ..accounting import sale_effects, totals
from ..database import get_db
from ..guards import export_guard_dependency
from ..models import Branch, Expense, Medicine, MedicineBatch, Sale, SaleItem, User
from ..permissions import can_see_profit, effective_roles
from ..security import get_current_user
from ..services import D, build_excel_report, build_pdf_report, money_float
from .. import clock

router = APIRouter()

EXPENSE_AR = {"salaries": "المرتبات", "rent": "الإيجار", "utilities": "المرافق", "marketing": "التسويق", "maintenance": "الصيانة", "other": "أخرى"}


def _month_bounds(month: Optional[str]) -> tuple[date, date, str]:
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise HTTPException(status_code=400, detail="month must look like 2026-11")
        y, m = int(month[:4]), int(month[5:])
        try:
            check_year_month(y, m)
        except HTTPException:
            raise HTTPException(status_code=400, detail="month must look like 2026-11")
    else:
        t = clock.today()
        y, m = t.year, t.month
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), f"{y:04d}-{m:02d}"


def _pct(cur: Decimal, prev: Decimal) -> Optional[float]:
    if prev == 0:
        return None
    return float(((cur - prev) / abs(prev) * Decimal("100")).quantize(Decimal("0.1")))


def _owner(user: User) -> None:
    if not can_see_profit(user):
        raise HTTPException(status_code=403, detail="This report is for the owner only.")


def _pnl_numbers(db: Session, first: date, last: date, branch_id: Optional[int]) -> dict:
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    # aggregate in SQL instead of loading every sale row of the month
    t = totals(sale_effects(db, lo, hi, branch_id))
    eq = db.query(Expense.category, func.coalesce(func.sum(Expense.amount), 0.0)).filter(
        Expense.expense_date >= first, Expense.expense_date <= last, Expense.category != "supplier_payment"
    )
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    invoices, revenue, cogs, tax = t["invoices"], t["revenue"], t["cogs"], t["tax"]
    refunded_count, refunded_total = t["refunded_count"], t["refund_total"] - t["refund_tax"]
    by_cat: dict[str, Decimal] = {cat: D(str(amt)) for cat, amt in eq.group_by(Expense.category).all()}
    opex = sum(by_cat.values(), Decimal("0"))
    gross = revenue - cogs
    users = db.query(User).filter(User.is_active == True)  # noqa: E712
    if branch_id:
        users = users.filter(User.branch_id == branch_id)
    payroll_monthly = sum((D(u.salary or 0) for u in users.all()), Decimal("0"))
    payroll_unrecorded = max(payroll_monthly - by_cat.get("salaries", Decimal("0")), Decimal("0"))
    return {
        "payroll_monthly": payroll_monthly, "payroll_unrecorded": payroll_unrecorded,
        "net_before_estimate": gross - opex,
        "invoices": invoices, "revenue": revenue, "cogs": cogs, "gross": gross, "tax": tax,
        "opex_by_category": by_cat, "opex": opex, "net": gross - opex - payroll_unrecorded,
        "refunded_count": refunded_count, "refunded_total": refunded_total,
    }


@router.get("/api/reports/profit-loss")
def profit_loss(
    month: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _owner(current_user)
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise HTTPException(status_code=400, detail="Branch not found.")
    first, last, label = _month_bounds(month)
    cur = _pnl_numbers(db, first, last, branch_id)
    pfirst = (first - timedelta(days=1)).replace(day=1)
    prev = _pnl_numbers(db, pfirst, first - timedelta(days=1), branch_id)

    payroll_monthly, payroll_unrecorded = cur["payroll_monthly"], cur["payroll_unrecorded"]

    def margin(x: dict) -> float:
        return float((x["gross"] / x["revenue"] * Decimal("100")).quantize(Decimal("0.1"))) if x["revenue"] else 0.0

    return {
        "month": label, "branch_id": branch_id, "date_from": first.isoformat(), "date_to": last.isoformat(),
        "invoices": cur["invoices"],
        "revenue": money_float(cur["revenue"]), "cogs": money_float(cur["cogs"]),
        "gross_profit": money_float(cur["gross"]), "gross_margin_pct": margin(cur),
        "expenses": [{"category": k, "amount": money_float(v)} for k, v in sorted(cur["opex_by_category"].items(), key=lambda kv: kv[1], reverse=True)],
        "total_expenses": money_float(cur["opex"]), "net_profit": money_float(cur["net"]),
        "net_margin_pct": float((cur["net"] / cur["revenue"] * Decimal("100")).quantize(Decimal("0.1"))) if cur["revenue"] else 0.0,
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
            "revenue_change_pct": _pct(cur["revenue"], prev["revenue"]),
            "gross_profit_change_pct": _pct(cur["gross"], prev["gross"]),
            "net_profit_change_pct": _pct(cur["net"], prev["net"]),
        },
    }


@router.get("/api/reports/profit-loss/export")
def profit_loss_export(
    month: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    d = profit_loss(month=month, branch_id=branch_id, db=db, current_user=current_user)
    ar = lang == "ar"
    t = (lambda en, a: a if ar else en)
    m = lambda x: f"{x:.2f}"  # noqa: E731
    rows = [
        [t("Revenue (net of tax, after refunds)", "الإيرادات (بدون الضريبة، بعد المرتجعات)"), m(d["revenue"])],
        [t("Cost of goods sold", "تكلفة البضاعة المباعة"), m(d["cogs"])],
        [t("Gross profit", "إجمالي الربح"), m(d["gross_profit"])],
        [t("Gross margin %", "هامش الربح الإجمالي %"), f"{d['gross_margin_pct']:.1f}"],
    ]
    rows += [[f"  {EXPENSE_AR.get(e['category'], e['category']) if ar else e['category']}", m(e["amount"])] for e in d["expenses"]]
    rows += [
        [t("Total operating expenses", "إجمالي المصروفات التشغيلية"), m(d["total_expenses"])],
        [t("Estimated payroll (not recorded as an expense yet), deducted", "مرتبات تقديرية (لم تسجل كمصروف) محسومة"), m(d["info"]["payroll_estimate_deducted"])],
        [t("Net profit", "صافي الربح"), m(d["net_profit"])],
        [t("Net margin %", "هامش صافي الربح %"), f"{d['net_margin_pct']:.1f}"],
        [t("Tax collected (owed to the tax authority, not revenue)", "الضريبة المحصلة (مستحقة للدولة وليست إيرادا)"), m(d["info"]["tax_collected"])],
        [t("Info: refunds made this month (already taken out of revenue)", "معلومة: مرتجعات هذا الشهر (محسومة من الإيرادات)"), m(d["info"]["refunds_total"])],
    ]
    headers = [t("Item", "البند"), t("Amount (EGP)", "المبلغ (ج.م)")]
    stamp = clock.now().strftime("%Y-%m-%d %H:%M")
    title = f"فارما كور: الأرباح والخسائر {d['month']}" if ar else f"PharmaCore Profit and Loss {d['month']}"
    subtitle = f"تاريخ الإصدار: {stamp}" if ar else f"Generated on {stamp}"
    if fmt == "pdf":
        return Response(content=build_pdf_report(title, subtitle, headers, rows, lang=lang), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=pharmacore_profit_loss_{d['month']}.pdf"})
    return Response(content=build_excel_report("الأرباح والخسائر" if ar else "profit_loss", headers, rows, lang=lang, money_cols=[1], text_cols=[0]),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_profit_loss_{d['month']}.xlsx"})


@router.get("/api/reports/product-movement")
def product_movement(
    days: int = Query(default=30, ge=1, le=365),
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Best sellers in the last N days, and slow movers: stocked products that did not sell in that window."""
    if not effective_roles(current_user) & {"admin", "pharmacist", "inventory_manager"}:
        raise HTTPException(status_code=403, detail="Permission denied.")
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise HTTPException(status_code=400, detail="Branch not found.")
    show_cost = can_see_profit(current_user)
    since = datetime.combine(clock.today() - timedelta(days=days - 1), datetime.min.time())

    iq = (
        db.query(SaleItem.medicine_id, SaleItem.unit, func.sum(SaleItem.quantity), func.sum(SaleItem.line_total))
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed", Sale.created_at >= since)
    )
    if branch_id:
        iq = iq.filter(Sale.branch_id == branch_id)
    sold: dict[int, dict] = {}
    for mid, unit, qty, total in iq.group_by(SaleItem.medicine_id, SaleItem.unit).all():
        r = sold.setdefault(mid, {"boxes": 0, "loose": 0, "revenue": Decimal("0"), "cost": Decimal("0")})
        r["boxes" if (unit or "box") == "box" else "loose"] += int(qty or 0)
        r["revenue"] += D(total or 0)
    if show_cost:
        for mid, qty, cost in (
            db.query(SaleItem.medicine_id, SaleItem.quantity, SaleItem.unit_cost)
            .join(Sale, Sale.id == SaleItem.sale_id)
            .filter(Sale.status == "completed", Sale.created_at >= since, *([Sale.branch_id == branch_id] if branch_id else []))
            .all()
        ):
            sold[mid]["cost"] += D(qty) * D(cost or 0)

    meds = {m.id: m for m in db.query(Medicine).filter(Medicine.is_active == True).all()}  # noqa: E712

    def name(m: Medicine) -> dict:
        return {"medicine_id": m.id, "name_en": m.name_en, "name_ar": m.name_ar, "barcode": m.barcode, "category": m.category}

    ranked = sorted(sold.items(), key=lambda kv: (kv[1]["revenue"], kv[1]["boxes"]), reverse=True)
    top = []
    for mid, r in ranked:
        if mid not in meds or len(top) >= limit:
            continue
        row = {**name(meds[mid]), "boxes_sold": r["boxes"], "loose_units_sold": r["loose"], "revenue": money_float(r["revenue"])}
        if show_cost:
            row["profit"] = money_float(r["revenue"] - r["cost"])
        top.append(row)

    bq = db.query(MedicineBatch.medicine_id, func.sum(MedicineBatch.quantity), func.sum(MedicineBatch.quantity * MedicineBatch.purchase_price)).filter(
        MedicineBatch.quantity > 0, MedicineBatch.status == "active", MedicineBatch.expiry_date > clock.today())
    if branch_id:
        bq = bq.filter(MedicineBatch.branch_id == branch_id)
    stock = {mid: (int(q or 0), D(v or 0)) for mid, q, v in bq.group_by(MedicineBatch.medicine_id).all()}
    last_sale = dict(
        db.query(SaleItem.medicine_id, func.max(Sale.created_at)).join(Sale, Sale.id == SaleItem.sale_id)
        .filter(Sale.status == "completed", *([Sale.branch_id == branch_id] if branch_id else [])).group_by(SaleItem.medicine_id).all()
    )
    slow = []
    for mid, (qty, value) in stock.items():
        if mid in meds and mid not in sold:
            ls = last_sale.get(mid)
            row = {**name(meds[mid]), "stock_boxes": qty, "last_sale": ls.date().isoformat() if ls else None,
                   "days_since_last_sale": (clock.today() - ls.date()).days if ls else None}
            if show_cost:
                row["stock_cost_value"] = money_float(value)
            slow.append((value if show_cost else Decimal(qty), row))
    slow.sort(key=lambda x: x[0], reverse=True)
    out = {"days": days, "branch_id": branch_id, "top": top, "slow": [r for _, r in slow[:limit * 2]], "slow_total": len(slow)}
    if show_cost:
        out["slow_stock_cost_value"] = money_float(sum((stock[mid][1] for mid in stock if mid in meds and mid not in sold), Decimal("0")))
    return out
