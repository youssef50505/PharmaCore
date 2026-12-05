"""Monthly profit and loss (owner only) and the top / slow moving products report.

Both are read only: they never write and never touch the medicines data. Money is Decimal; floats appear only in the output.
Profit and loss follows the same accrual view as the finance page: revenue of completed sales, minus the cost of goods
sold when they were sold, minus operating expenses of the month (supplier payments are not deducted twice)."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.models import User
from app.core.security import get_current_user
from app.modules.analytics import report_extras_service as svc
from app.modules.analytics.report_extras_service import EXPENSE_AR  # noqa: F401  (kept importable from the router)

router = APIRouter()


@router.get("/api/reports/profit-loss")
def profit_loss(
    month: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return svc.profit_loss(db, month, branch_id, current_user)


@router.get("/api/reports/vat")
def vat_report(
    month: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Output VAT of a month for the tax return: taxable sales (net of tax), tax collected, tax given back on refunds
    (on the refund day, accounting.py) and the net tax due, with one row per day. Input VAT is the owner-entered tax on
    purchase orders received in the month (issue 242): `input_vat_recorded` says whether any was entered, `input_vat`
    is the total (booked like the ledger - capped at each order's received value) and `net_vat_payable` nets it against
    the output. `net_tax_due` stays the output-only figure it always was, so existing consumers are unchanged."""
    return svc.vat_report(db, month, branch_id, current_user)


@router.get("/api/reports/profit-loss/export")
def profit_loss_export(
    month: Optional[str] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    return svc.profit_loss_export(db, month, branch_id, fmt, lang, current_user)


@router.get("/api/reports/product-movement")
def product_movement(
    days: int = Query(default=30, ge=1, le=365),
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Best sellers in the last N days, and slow movers: stocked products that did not sell in that window."""
    return svc.product_movement(db, days, branch_id, limit, current_user)
