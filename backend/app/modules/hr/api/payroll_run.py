"""Owner-only payroll run (modules/hr/payroll_run.py): see who is paid for a locked month and pay the rest."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.hr import payroll_run

router = APIRouter()
owner_only = require_roles(["admin"])
MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


class RunIn(BaseModel):
    month: str = Field(pattern=MONTH)
    payment_method: str = Field(default="bank_transfer", max_length=40)


@router.get("/api/payroll/run")
def run_status(month: str = Query(pattern=MONTH), db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """Net pay per employee and whether it was paid. An open month is computed live, so it can be read and paid before
    its last day; `locked` says which figures were returned."""
    return payroll_run.run_status(db, month, current_user)


@router.post("/api/payroll/run")
def run_payroll(body: RunIn, db: Session = Depends(get_db), current_user: User = Depends(owner_only)):
    """Pay every unpaid employee of a locked month: one salaries expense each (dated the month's last day). Safe to repeat:
    employees already paid are skipped. 409 period_closed if the month is closed in the books."""
    return payroll_run.run_payroll(db, current_user, body.month, body.payment_method, current_user.branch_id)
