"""Owner-only read access to the derived double-entry ledger (modules/finance/ledger.py)."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.permissions import can_see_profit
from app.core.security import get_current_user
from app.models import Branch, User
from app.modules.finance import ledger
from app.shared.services import money_float

router = APIRouter()


def _check(db: Session, current_user: User, date_from: date, date_to: date, branch_id: Optional[int]) -> None:
    if not can_see_profit(current_user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")
    if date_from > date_to:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if (date_to - date_from).days > 731:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")


@router.get("/api/ledger/accounts")
def chart_of_accounts(current_user: User = Depends(get_current_user)):
    if not can_see_profit(current_user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")
    return [{"code": k, "name_en": v[0], "name_ar": v[1], "type": v[2]} for k, v in sorted(ledger.ACCOUNTS.items())]


@router.get("/api/ledger/journal")
def journal(date_from: date = Query(...), date_to: date = Query(...), branch_id: Optional[int] = Query(default=None),
            db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Balanced journal entries for the period, oldest first. Each entry says which kind of record produced it."""
    _check(db, current_user, date_from, date_to, branch_id)
    entries = ledger.journal(db, date_from, date_to, branch_id)
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id, "entries": [
        {"date": e["date"].isoformat(), "source": e["source"], "memo": e["memo"],
         "lines": [{"account": a, "debit": money_float(d), "credit": money_float(c)} for a, d, c in e["lines"]]}
        for e in entries]}


@router.get("/api/ledger/trial-balance")
def trial_balance(date_from: date = Query(...), date_to: date = Query(...), branch_id: Optional[int] = Query(default=None),
                  db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Debit and credit totals per account for the period. `balanced` is always true; `net_income` equals the profit
    and loss before payroll estimates. Opening balances are not recorded, so asset accounts show movement only."""
    _check(db, current_user, date_from, date_to, branch_id)
    tb = ledger.trial_balance(ledger.journal(db, date_from, date_to, branch_id))
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id,
            "opening_balances_recorded": False, **tb}
