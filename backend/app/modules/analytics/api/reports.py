"""Sales analytics, branch comparison, expiry by branch and the report exports.

HTTP routes only: the logic lives in `app.modules.analytics.reports_service`."""

from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import User
from app.core.access import require_page_roles
from app.core.permissions import permissions_for
from app.core.errors import ApiError
from app.core.security import get_current_user, require_capability
from app.modules.analytics import reports_service



from app.modules.analytics.reports_service import (  # noqa: F401  (names other modules and tests import from here)
    sales_totals as _sales_totals,
    smallest_units as _smallest_units,
    medicine_rows as _medicine_rows,
    employee_performance as _employee_performance,
    category_breakdown as _category_breakdown,
    period_comparison as _period_comparison,
    without_profit as _without_profit,
    check_export_access as _check_export_access,
    ANALYTICS_DEFAULT_DAYS,
)

_PAGE = "reports"
router = APIRouter()

_view_staff = require_capability("view_staff")


def employee_sales_guard(current_user: User = Depends(_view_staff)) -> User:
    """view_staff plus the Reports page: taking the page away from an employee closes this API too."""
    if "reports" not in permissions_for(current_user)["pages"]:
        raise ApiError(403, "page_forbidden", f"Permission denied. No access to the {_PAGE} page.")
    return current_user


@router.get("/api/reports/employee-sales")
def employee_sales_report(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    user_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(employee_sales_guard),
):
    """Per-employee sales report: invoices, net sales, discounts and refunds for a period."""
    return reports_service.employee_sales_report(branch_id=branch_id, date_from=date_from, date_to=date_to, user_id=user_id, db=db, current_user=current_user)


@router.get("/api/reports/analytics")
def reports_analytics(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    all_time: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """Sales analytics for a period, compared with the previous period of the same length, with a daily series.
    Without dates it covers the last ANALYTICS_DEFAULT_DAYS days (all-time scanned every sale: 1.6 s at 200k sales).
    `all_time=true` and no dates keeps the old all-time totals."""
    return reports_service.reports_analytics(branch_id=branch_id, date_from=date_from, date_to=date_to, all_time=all_time, db=db, current_user=current_user)


@router.get("/api/reports/sales-by-medicine")
def sales_by_medicine(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """Revenue, profit and units per medicine for a period, net of refunds, with the period totals."""
    return reports_service.sales_by_medicine_report(branch_id=branch_id, date_from=date_from, date_to=date_to, db=db, current_user=current_user)


@router.get("/api/reports/sales-by-customer")
def sales_by_customer(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """Invoices, revenue (net of tax and of the period's refunds) and current debt per customer for a period."""
    return reports_service.sales_by_customer_report(branch_id=branch_id, date_from=date_from, date_to=date_to, db=db, current_user=current_user)


@router.get("/api/reports/vat-by-treatment")
def vat_by_treatment_report(
    branch_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """Turnover and output VAT per VAT treatment over a date range, summed from the stored sale lines (#1683).

    The month-based /api/reports/vat answers "what do I owe"; this answers "which lines made up the taxable figure",
    so an exempt medicine mis-charged at the shop rate is visible as money instead of hiding inside one total.
    """
    return reports_service.vat_report(branch_id=branch_id, date_from=date_from, date_to=date_to, db=db, current_user=current_user)


@router.get("/api/reports/purchases-by-supplier")
def purchases_by_supplier(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """What was bought from and paid to each supplier in a period, on the supplier statement's basis
    (received value plus the invoice VAT, and the payments made), so a row equals that supplier's statement.
    Supplier accounts are pharmacy-wide, so there is no branch filter."""
    return reports_service.purchases_by_supplier_report(date_from=date_from, date_to=date_to, db=db, current_user=current_user)


@router.get("/api/reports/branch-comparison")
def branch_comparison(
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin"])),
):
    """Sales, profit and invoices per branch for a period, with the change against the previous
    period of the same length. Owner only (it compares branches)."""
    return reports_service.branch_comparison(date_from=date_from, date_to=date_to, db=db, current_user=current_user)


@router.get("/api/reports/expiry-by-branch")
def expiry_by_branch(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """Cost value of expired and soon-to-expire stock per branch. The window follows the
    near_expiry_days setting. Cost data, so owner and inventory manager only."""
    return reports_service.expiry_by_branch(db=db, current_user=current_user)


@router.get("/api/reports/expiry-action")
def expiry_action(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("reports", ["admin", "pharmacist", "inventory_manager"])),
):
    """Every batch a pharmacist has to do something about, with what it would still sell for. Never cost:
    that stays in expiry-by-branch, which keeps its own permissions. A pharmacist sees his own branch."""
    return reports_service.expiry_action_report(db=db, current_user=current_user, branch_id=branch_id)


@router.get("/api/reports/export")
def export_report(
    report_type: str = Query(pattern="^(sales|sales_by_medicine|sales_by_customer|expiry_action|inventory|low_stock|expired|financial|suppliers|purchases|purchases_by_supplier|attendance|daily_profit|payables_aging|notifications)$"),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    branch_id: Optional[int] = Query(default=None),
    month: Optional[str] = Query(default=None, pattern=r"^\d{4}-\d{2}$"),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    return reports_service.export_report(report_type=report_type, fmt=fmt, branch_id=branch_id, month=month, date_from=date_from, date_to=date_to, lang=lang, db=db, current_user=current_user, _guard=_guard)
