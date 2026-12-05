"""Daily closing: one page for the owner with the day's sales, returns, expenses, the drawer counts of every shift
and a reconciliation of the counted cash against what the system recorded.

Owner, or a shift manager holding the expected-cash grant: the expected drawer amount and the variances are what
the blind close hides from everyone else, so an assistant holding that grant (or anyone outside the shift-manager
role) does not get the branch's day.
All money is Decimal; floats appear only in the JSON output."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.guards import export_guard_dependency
from app.core.security import get_current_user
from app.models import User
# build_closing and closing_export_rows live in pos/daily_closing_service.py; they stay importable from here.
from app.modules.pos.daily_closing_service import (  # noqa: F401
    AR_METHODS,
    _branch,
    _require_report_access,
    build_closing,
    closing_export,
    closing_export_rows,
    closing_page,
)

router = APIRouter()


@router.get("/api/finance/daily-closing")
def daily_closing(
    day: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return closing_page(db, day, branch_id, current_user)


@router.get("/api/finance/daily-closing/export")
def daily_closing_export(
    day: Optional[date] = Query(default=None),
    branch_id: Optional[int] = Query(default=None),
    fmt: str = Query(default="pdf", pattern="^(pdf|xlsx)$"),
    lang: str = Query(default="en", pattern="^(en|ar)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    _guard: None = Depends(export_guard_dependency)):
    return closing_export(day, branch_id, fmt, lang, db, current_user)
