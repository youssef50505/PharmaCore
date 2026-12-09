"""Employee advances and loans (owner only). An advance is repaid in monthly installments that the
payroll sheet shows as a separate deduction line. The owner can skip a month (the installment moves to the end)."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from decimal import Decimal
from app.core.database import WRITE_LOCK, get_db
from app.models import User
from app.core.security import require_roles
from app.modules.hr import advance_service as svc
from app.modules.hr.advance_service import MAX_INSTALLMENTS
from app.modules.hr.advance_service import month_deductions  # noqa: F401  (kept importable from the router)

router = APIRouter()
owner_only = require_roles(["admin"])


class AdvanceCreate(BaseModel):
    user_id: int
    amount: Decimal = Field(gt=0, le=10_000_000, allow_inf_nan=False)
    advance_date: date
    installments: int = Field(default=1, ge=1, le=MAX_INSTALLMENTS)
    note: str = Field(default="", max_length=255)
    # how the money left: the drawer (default) or a bank transfer. The ledger posts it on the advance date.
    payment_method: str = Field(default="cash", pattern="^(cash|bank_transfer)$")


class SkipIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    reason: str = Field(default="", max_length=255)


class SettleIn(BaseModel):
    period: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=255)


@router.post("/api/advances")
def create_advance(payload: AdvanceCreate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    emp, total = svc.check_create(db, payload)
    with WRITE_LOCK:
        return svc.create_advance_locked(db, request, current_user, emp, payload, total)


@router.get("/api/advances")
def list_advances(user_id: Optional[int] = Query(default=None), status: Optional[str] = Query(default=None, pattern="^(active|settled|cancelled)$"),
                  limit: int = Query(default=300, ge=1, le=1000), offset: int = Query(default=0, ge=0),
                  db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    return svc.list_advances(db, user_id, status, limit, offset)


@router.get("/api/advances/balances")
def balances(db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """Outstanding amount per employee (only employees who have an active advance)."""
    return svc.balances(db)


@router.post("/api/advances/{advance_id}/skip")
def skip_installment(advance_id: int, payload: SkipIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        return svc.skip_installment(db, advance_id, payload, request, current_user)


@router.post("/api/advances/{advance_id}/cancel")
def cancel_advance(advance_id: int, payload: CancelIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    with WRITE_LOCK:
        return svc.cancel_advance(db, advance_id, payload, request, current_user)


@router.post("/api/advances/settle")
def settle_month(payload: SettleIn, request: Request, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """After the month's payroll is final: mark that month's due installments paid. Fully repaid advances become settled.
    In a locked month, an employee whose installments exceed pay + bonus is never paid, so only pay + bonus is
    recovered and the rest is carried to the end of the schedule instead of vanishing (issue 447)."""
    svc.check_settle_period(payload)
    with WRITE_LOCK:
        return svc.settle_month(db, payload, request, current_user)
