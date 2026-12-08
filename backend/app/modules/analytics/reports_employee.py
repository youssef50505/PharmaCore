"""Employee sales for the analytics reports: what each cashier sold, discounted and refunded.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models import Sale, SaleItem, SaleReturn, StockMovement, User
from app.modules.analytics.reports_schemas import _Scope
from app.modules.finance.accounting import cashier_effects
from app.shared.services import D, money_float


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
    # the discount column is every discount the invoice carries: the invoice's own plus the lines' own, which live on
    # `SaleItem.discount_amount` and are not part of `Sale.discount_amount` (#2088)
    line_discounts = (db.query(func.coalesce(func.sum(func.coalesce(SaleItem.discount_amount, 0)), 0))
                      .filter(SaleItem.sale_id == Sale.id).correlate(Sale).scalar_subquery())
    sales = q.with_entities(Sale.id, Sale.cashier_id, Sale.status, Sale.total_amount, Sale.discount_amount,
                            line_discounts.label("line_discounts")).all()

    rows: dict = {}
    for s in sales:
        r = _employee_bucket(rows, s.cashier_id)
        if s.status == "completed":
            r["transactions"] += 1
            r["total"] += D(s.total_amount)
            r["discounts"] += D(s.discount_amount) + D(s.line_discounts)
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
