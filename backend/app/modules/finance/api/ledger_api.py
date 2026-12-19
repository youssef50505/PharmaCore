"""Owner-only read access to the derived double-entry ledger (modules/finance/ledger.py)."""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models import User
from app.modules.finance.ledger_service import (
    CloseIn,
    OpeningBalancesIn,
    PartyCorrectionIn,
    PartyOpeningsIn,
    SettlementIn,
    ReopenIn,
    balance_sheet_view,
    cash_flow_view,
    chart_of_accounts_view,
    close_period_flow,
    correct_party_opening_flow,
    get_opening_balances_view,
    get_stock_records_value,
    get_party_openings_view,
    journal_view,
    list_periods_view,
    post_party_openings_flow,
    reconciliation_view,
    record_settlement_flow,
    reopen_period_flow,
    recognised_opening_stock_view,
    set_opening_balances_flow,
    statutory_dues_view,
    trial_balance_view,
)

router = APIRouter()


@router.get("/api/ledger/accounts")
def chart_of_accounts(current_user: User = Depends(get_current_user)):
    return chart_of_accounts_view(current_user)


@router.get("/api/ledger/journal")
def journal(date_from: date = Query(...), date_to: date = Query(...), branch_id: Optional[int] = Query(default=None),
            db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Balanced journal entries for the period, oldest first. Each entry says which kind of record produced it."""
    return journal_view(date_from, date_to, branch_id, db, current_user)


@router.get("/api/ledger/trial-balance")
def trial_balance(date_from: date = Query(...), date_to: date = Query(...), branch_id: Optional[int] = Query(default=None),
                  db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Debit and credit totals per account for the period. `balanced` is always true; `net_income` equals the profit
    and loss before payroll estimates. `opening_balances_recorded` says whether the owner entered opening balances;
    `opening_included` says whether they fall inside this period and shop-wide view (otherwise asset accounts show movement only)."""
    return trial_balance_view(date_from, date_to, branch_id, db, current_user)


@router.get("/api/ledger/opening-balances")
def get_opening_balances(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return get_opening_balances_view(db, current_user)


@router.get("/api/ledger/stock-value")
def stock_records_value(as_of: date = Query(...), db: Session = Depends(get_db),
                        current_user: User = Depends(get_current_user)):
    """The value the stock records state on `as_of` - the figure the opening inventory balance has to agree with."""
    return get_stock_records_value(db, current_user, as_of)


@router.get("/api/ledger/opening-stock")
def recognised_opening_stock(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db),
                            current_user: User = Depends(get_current_user)):
    """Every medicine whose starting value was recognised from its first stock movement, because no opening figure
    states it: the entry is Dr 1200 Inventory / Cr 3000 Owner equity, and `total` is what that rule has booked."""
    return recognised_opening_stock_view(as_of, db, current_user)


@router.put("/api/ledger/opening-balances")
def set_opening_balances(body: OpeningBalancesIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner enters what the shop had on `as_of` (cash, bank, stock value, owed by customers, owed to suppliers). Each save is a new
    version; earlier versions are kept, so nothing is lost."""
    return set_opening_balances_flow(body, db, current_user)


@router.get("/api/ledger/opening-balances/parties")
def get_party_openings(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return get_party_openings_view(db, current_user)


@router.post("/api/ledger/opening-balances/parties")
def post_party_openings(body: PartyOpeningsIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """First-day setup: what each supplier is owed and what each customer owes, on `as_of`. Safe to repeat: a party that already
    has the same amount is skipped, a different amount is refused (409) and nothing is saved. The amounts go into the supplier and
    customer balances and into the opening ledger totals, so the reconciliation matches."""
    return post_party_openings_flow(body, db, current_user)


@router.post("/api/ledger/opening-balances/parties/correct")
def correct_party_opening(body: PartyCorrectionIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Change one recorded opening. Needs a reason; written to the audit log as a warning with the old and new amount."""
    return correct_party_opening_flow(body, db, current_user)


@router.get("/api/ledger/balance-sheet")
def balance_sheet(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db),
                  current_user: User = Depends(get_current_user)):
    """Assets, liabilities and equity on a day (default today), shop wide. `balanced` is always true.

    `opening_balances_recorded` says whether the opening snapshot is part of this sheet, `opening_as_of` is the day it
    was taken, and `before_opening` is true when the day asked for is earlier than that: the sheet then shows the
    records booked up to that day and leaves the snapshot out, and `warnings` says so in words."""
    return balance_sheet_view(as_of, db, current_user)


@router.get("/api/ledger/periods")
def list_periods(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The months the owner closed, newest first, with the figures kept at close time."""
    return list_periods_view(db, current_user)


@router.post("/api/ledger/periods/{month}/close")
def close_period(month: str, body: CloseIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Close a finished month (YYYY-MM): its expenses are frozen and its figures kept. 409 month_not_finished before the
    month is over, 409 period_already_closed if it already is."""
    return close_period_flow(month, body, db, current_user)


@router.post("/api/ledger/periods/{month}/reopen")
def reopen_period(month: str, body: ReopenIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Reopen a closed month. A reason is required (400 period_reopen_reason_required); the reopen is audited."""
    return reopen_period_flow(month, body, db, current_user)


@router.get("/api/ledger/statutory-dues")
def statutory_dues(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """What the payroll books still owe the insurance and tax authority: 2200 employee insurance withheld, 2210 income
    tax withheld and 2220 the employer's own share, and the remittances already recorded."""
    return statutory_dues_view(db, current_user)


@router.post("/api/ledger/statutory-dues/settlements")
def record_statutory_settlement(body: SettlementIn, db: Session = Depends(get_db),
                                current_user: User = Depends(get_current_user)):
    """Pay the authority: the amount actually remitted closes 2200, 2210 and 2220 in that order for no more than each
    still owes, and the ledger debits them and credits the drawer or the bank, so the profit and loss is not charged
    twice. 409 period_closed names the month the owner closed; 400 settlement_exceeds_balance refuses more than is owed."""
    return record_settlement_flow(body, db, current_user)


@router.get("/api/ledger/cash-flow")
def cash_flow(date_from: date = Query(...), date_to: date = Query(...), branch_id: Optional[int] = Query(default=None),
              db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Cash and bank money in and out for the period, one line per kind of record (sales, refunds, supplier payments,
    expenses, opening), with the opening and closing position."""
    return cash_flow_view(date_from, date_to, branch_id, db, current_user)


@router.get("/api/ledger/reconciliation")
def reconciliation(as_of: Optional[date] = Query(default=None), db: Session = Depends(get_db),
                   current_user: User = Depends(get_current_user)):
    """Ledger payables against the sum of supplier balances due. `payables.difference` is ledger minus suppliers."""
    return reconciliation_view(as_of, db, current_user)
