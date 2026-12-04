"""Owner-only read access to the derived double-entry ledger (modules/finance/ledger.py)."""
from datetime import date
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import clock
from app.core.database import get_db
from app.core.errors import ApiError
from app.core.permissions import can_see_profit, is_owner
from app.core.security import get_current_user, log_audit
from app.models import Branch, OpeningBalance, PartyOpeningBalance, User
from app.modules.finance import ledger, opening_parties, period_close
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
    and loss before payroll estimates. `opening_balances_recorded` says whether the owner entered opening balances;
    `opening_included` says whether they fall inside this period and shop-wide view (otherwise asset accounts show movement only)."""
    _check(db, current_user, date_from, date_to, branch_id)
    tb = ledger.trial_balance(ledger.journal(db, date_from, date_to, branch_id))
    op = ledger.current_opening(db)
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id,
            "opening_balances_recorded": bool(op), "opening_as_of": op["as_of"].isoformat() if op else None,
            "opening_included": bool(op) and not branch_id and date_from <= op["as_of"] <= date_to, **tb}


class OpeningBalancesIn(BaseModel):
    as_of: date
    cash: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("999999999999"))
    bank: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("999999999999"))
    inventory: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("999999999999"))
    receivables: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("999999999999"))
    insurance_receivables: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("999999999999"))
    payables: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("999999999999"))
    note: str = Field(default="", max_length=255)


def _owner(user: User) -> None:
    """Read gate: profit visibility, which the owner may grant to a single employee."""
    if not can_see_profit(user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")


def _owner_write(user: User) -> None:
    """Write gate for the books. see_profit is a read capability the staff page offers as a grant, so it must
    never open a write: opening balances, closing a month and reopening one are the owner's alone."""
    if not is_owner(user):
        raise ApiError(403, "owner_only", "Only the owner can change the books.")


def _opening_out(op: Optional[dict]) -> dict:
    if not op:
        return {"recorded": False}
    a = op["amounts"]
    return {"recorded": True, "version": op["version"], "as_of": op["as_of"].isoformat(), "note": op["note"],
            "cash": money_float(a.get("1000", 0)), "bank": money_float(a.get("1010", 0)),
            "inventory": money_float(a.get("1200", 0)), "receivables": money_float(a.get("1100", 0)),
            "insurance_receivables": money_float(a.get("1110", 0)), "payables": money_float(a.get("2000", 0))}


@router.get("/api/ledger/opening-balances")
def get_opening_balances(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _owner(current_user)
    return _opening_out(ledger.current_opening(db))


@router.put("/api/ledger/opening-balances")
def set_opening_balances(body: OpeningBalancesIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner enters what the shop had on `as_of` (cash, bank, stock value, owed by customers, owed to suppliers). Each save is a new
    version; earlier versions are kept, so nothing is lost."""
    _owner_write(current_user)
    # payables and receivables that are itemised per supplier / customer are changed through the correction, never overwritten here
    cur = ledger.current_opening(db)
    for kind, acct, sent in (("supplier", "2000", body.payables), ("customer", "1100", body.receivables)):
        if db.query(PartyOpeningBalance.id).filter(PartyOpeningBalance.kind == kind).first() and Decimal(str(cur["amounts"].get(acct, 0))) != sent:
            raise ApiError(409, "opening_itemised", f"The {'payables' if kind == 'supplier' else 'receivables'} opening is itemised per {kind}; "
                           "change it with the per-party correction. Send the current figure to leave it as it is.")
    version = int(db.query(func.max(OpeningBalance.version)).scalar() or 0) + 1
    for code, amount in (("1000", body.cash), ("1010", body.bank), ("1200", body.inventory), ("1100", body.receivables), ("1110", body.insurance_receivables), ("2000", body.payables)):
        db.add(OpeningBalance(version=version, as_of=body.as_of, account=code, amount=money_float(amount), note=body.note,
                              created_by=current_user.id))
    log_audit(db, "OPENING_BALANCES_SET", "opening_balances", str(version),
              f"as of {body.as_of}: cash {body.cash}, bank {body.bank}, stock {body.inventory}, receivables {body.receivables}, insurers {body.insurance_receivables}, payables {body.payables}", user=current_user)
    db.commit()
    return _opening_out(ledger.current_opening(db))


class PartyLineIn(BaseModel):
    id: int
    amount: Decimal = Field(ge=0, le=Decimal("999999999999"), decimal_places=2)


class PartyOpeningsIn(BaseModel):
    as_of: date
    suppliers: list[PartyLineIn] = Field(default_factory=list, max_length=2000)
    customers: list[PartyLineIn] = Field(default_factory=list, max_length=5000)
    note: str = Field(default="", max_length=255)
    already_in_balance: bool = False


class PartyCorrectionIn(BaseModel):
    kind: str = Field(pattern="^(supplier|customer)$")
    party_id: int
    amount: Decimal = Field(ge=0, le=Decimal("999999999999"), decimal_places=2)
    reason: str = Field(min_length=5, max_length=200)


@router.get("/api/ledger/opening-balances/parties")
def get_party_openings(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    _owner(current_user)
    return opening_parties.party_list(db)


@router.post("/api/ledger/opening-balances/parties")
def post_party_openings(body: PartyOpeningsIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """First-day setup: what each supplier is owed and what each customer owes, on `as_of`. Safe to repeat: a party that already
    has the same amount is skipped, a different amount is refused (409) and nothing is saved. The amounts go into the supplier and
    customer balances and into the opening ledger totals, so the reconciliation matches."""
    _owner_write(current_user)
    return opening_parties.post_party_openings(db, current_user, body.as_of, [(l.id, l.amount) for l in body.suppliers],
                                               [(l.id, l.amount) for l in body.customers], body.note, body.already_in_balance)


@router.post("/api/ledger/opening-balances/parties/correct")
def correct_party_opening(body: PartyCorrectionIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Change one recorded opening. Needs a reason; written to the audit log as a warning with the old and new amount."""
    _owner_write(current_user)
    return opening_parties.correct_party_opening(db, current_user, body.kind, body.party_id, body.amount, body.reason.strip())


@router.get("/api/ledger/balance-sheet")
def balance_sheet(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """Assets, liabilities and equity on a day (default today), shop wide. `balanced` is always true."""
    _owner(current_user)
    return ledger.balance_sheet(db, as_of or clock.today())


class CloseIn(BaseModel):
    note: str = Field(default="", max_length=255)


class ReopenIn(BaseModel):
    reason: str = Field(default="", max_length=255)


@router.get("/api/ledger/periods")
def list_periods(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The months the owner closed, newest first, with the figures kept at close time."""
    _owner(current_user)
    return period_close.list_closes(db)


@router.post("/api/ledger/periods/{month}/close")
def close_period(month: str, body: CloseIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Close a finished month (YYYY-MM): its expenses are frozen and its figures kept. 409 month_not_finished before the
    month is over, 409 period_already_closed if it already is."""
    _owner_write(current_user)
    return period_close.close_month(db, current_user, month, body.note)


@router.post("/api/ledger/periods/{month}/reopen")
def reopen_period(month: str, body: ReopenIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Reopen a closed month. A reason is required (400 period_reopen_reason_required); the reopen is audited."""
    _owner_write(current_user)
    return period_close.reopen_month(db, current_user, month, body.reason)


@router.get("/api/ledger/cash-flow")
def cash_flow(date_from: date = Query(...), date_to: date = Query(...), branch_id: Optional[int] = Query(default=None),
              db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Cash and bank money in and out for the period, one line per kind of record (sales, refunds, supplier payments,
    expenses, opening), with the opening and closing position."""
    _check(db, current_user, date_from, date_to, branch_id)
    return ledger.cash_flow(db, date_from, date_to, branch_id)


@router.get("/api/ledger/reconciliation")
def reconciliation(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Ledger payables against the sum of supplier balances due. `payables.difference` is ledger minus suppliers."""
    _owner(current_user)
    return ledger.reconciliation(db, as_of or clock.today())
