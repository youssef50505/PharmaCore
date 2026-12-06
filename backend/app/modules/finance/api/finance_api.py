"""Finance: summary and expenses. HTTP routes only; the rules live in `app.modules.finance.finance_service`."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_capability
from app.models import User
from app.shared.pagination import MAX_LIMIT
from app.modules.finance import finance_service as svc
from app.schemas import ExpenseCreate

router = APIRouter()


@router.get("/api/finance/summary")
def finance_summary(
    branch_id: Optional[int] = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
):
    return svc.finance_summary(db, current_user, branch_id, days, date_from, date_to)


@router.get("/api/finance/expenses")
def list_expenses(
    response: Response,
    branch_id: Optional[int] = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    limit: Optional[int] = Query(default=None, ge=1, le=MAX_LIMIT),  # no limit = the whole period, which the CSV export needs
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
):
    return svc.list_expenses(db, branch_id, days, date_from, date_to, limit, offset, response)


@router.post("/api/finance/expenses")
def create_expense(
    payload: ExpenseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
):
    return svc.create_expense(db, current_user, payload)


@router.put("/api/finance/expenses/{expense_id}")
def update_expense(
    expense_id: int,
    payload: ExpenseCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
    if_match: Optional[str] = Header(default=None),
):
    return svc.update_expense(db, current_user, expense_id, payload, if_match, request)


@router.delete("/api/finance/expenses/{expense_id}")
def delete_expense(
    expense_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_capability("finance")),
    if_match: Optional[str] = Header(default=None),
):
    return svc.delete_expense(db, current_user, expense_id, if_match, request)
