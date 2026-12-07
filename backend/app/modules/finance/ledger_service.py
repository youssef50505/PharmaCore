"""Owner-only ledger reads and the opening-balance / period-close writes, below the ledger router.

Moved verbatim from finance/api/ledger_api.py; the router keeps the routes and their docstrings.
"""
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.permissions import can_see_profit, is_owner
from app.core.security import log_audit
from app.models import Branch, OpeningBalance, PartyOpeningBalance, User
from app.modules.finance import ledger, opening_parties, period_close, statutory_dues
from app.shared.services import D, inventory_cost_on_hand, money_float


def _check(db: Session, current_user: User, date_from: date, date_to: date, branch_id: Optional[int]) -> None:
    if not can_see_profit(current_user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")
    if date_from > date_to:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if (date_to - date_from).days > 731:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")
    if branch_id and not db.query(Branch.id).filter(Branch.id == branch_id).first():
        raise ApiError(400, "branch_invalid", "Branch not found.")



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


class CloseIn(BaseModel):
    note: str = Field(default="", max_length=255)


class SettlementIn(BaseModel):
    """One payment to the insurance and tax authority. `paid_on` defaults to today: the day the money moves."""
    amount: Decimal = Field(gt=0, le=Decimal("999999999999"))
    payment_method: str = Field(default="cash", max_length=40)
    reference_no: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=255)
    branch_id: Optional[int] = None  # which branch's drawer a cash payment comes out of; default: the payer's branch
    paid_on: Optional[date] = None
    # which payable this payment closes. Left out, the amount is spread over the three payables in PAYABLES order, which
    # is the behaviour every existing caller gets; the screen always names one, because insurance and income tax are two
    # different offices with two different due dates and paying one of them must never close the other (#1319)
    authority: Optional[Literal["insurance", "tax", "employer"]] = None
    # the exact share of each office when one receipt covers more than one: the three lines are what the
    # person read off the receipt, and they must add up to `amount` (#1900)
    insurance_amount: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("999999999999"))
    tax_amount: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("999999999999"))
    employer_amount: Optional[Decimal] = Field(default=None, ge=0, le=Decimal("999999999999"))

    @field_validator("payment_method", mode="after")
    @classmethod
    def _normalize_method(cls, v):
        # "CASH" or " cash " must still be cash: the drawer and the ledger compare against the exact lowercase value
        return v.strip().lower() or "cash"


class ReopenIn(BaseModel):
    reason: str = Field(default="", max_length=255)



def chart_of_accounts_view(current_user: User) -> list:
    if not can_see_profit(current_user):
        raise ApiError(403, "report_owner_only", "This report is for the owner only.")
    return [{"code": k, "name_en": v[0], "name_ar": v[1], "type": v[2]} for k, v in sorted(ledger.ACCOUNTS.items())]


def journal_view(date_from: date, date_to: date, branch_id: Optional[int], db: Session, current_user: User) -> dict:
    _check(db, current_user, date_from, date_to, branch_id)
    entries = ledger.journal(db, date_from, date_to, branch_id)
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id, "entries": [
        {"date": e["date"].isoformat(), "source": e["source"], "memo": e["memo"],
         "lines": [{"account": a, "debit": money_float(d), "credit": money_float(c)} for a, d, c in e["lines"]]}
        for e in entries]}


def trial_balance_view(date_from: date, date_to: date, branch_id: Optional[int], db: Session, current_user: User) -> dict:
    _check(db, current_user, date_from, date_to, branch_id)
    tb = ledger.trial_balance(ledger.journal(db, date_from, date_to, branch_id))
    op = ledger.current_opening(db)
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id,
            "opening_balances_recorded": bool(op), "opening_as_of": op["as_of"].isoformat() if op else None,
            "opening_included": bool(op) and not branch_id and date_from <= op["as_of"] <= date_to, **tb}


def get_opening_balances_view(db: Session, current_user: User) -> dict:
    _owner(current_user)
    return _opening_out(ledger.current_opening(db))


def set_opening_balances_flow(body: OpeningBalancesIn, db: Session, current_user: User) -> dict:
    _owner_write(current_user)
    # payables and receivables that are itemised per supplier / customer are changed through the correction, never overwritten here
    cur = ledger.current_opening(db)
    # a new version replaces the opening on both dates: the one it is saved on and the one it takes over from
    period_close.assert_expense_day_open(db, body.as_of)
    if cur:
        period_close.assert_expense_day_open(db, cur["as_of"])
    for kind, acct, sent in (("supplier", "2000", body.payables), ("customer", "1100", body.receivables)):
        rows = db.query(PartyOpeningBalance).filter(PartyOpeningBalance.kind == kind).all()
        if rows:
            # The itemised rows can exist before any aggregate opening record does: the demo seed writes the debt the
            # shop carried on its first day that way, and an owner can post the per-party openings first. So the
            # figure to send back is the aggregate when there is one, and the party rows themselves when there is
            # not. Reading the aggregate unconditionally answered a missing record with a 500 instead of this refusal.
            current = cur["amounts"].get(acct, 0) if cur else sum((Decimal(str(r.amount or 0)) for r in rows), Decimal("0"))
            if Decimal(str(current)) != sent:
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


def get_party_openings_view(db: Session, current_user: User) -> dict:
    _owner(current_user)
    return opening_parties.party_list(db)


def post_party_openings_flow(body: PartyOpeningsIn, db: Session, current_user: User) -> dict:
    _owner_write(current_user)
    return opening_parties.post_party_openings(db, current_user, body.as_of, [(l.id, l.amount) for l in body.suppliers],
                                               [(l.id, l.amount) for l in body.customers], body.note, body.already_in_balance)


def correct_party_opening_flow(body: PartyCorrectionIn, db: Session, current_user: User) -> dict:
    _owner_write(current_user)
    return opening_parties.correct_party_opening(db, current_user, body.kind, body.party_id, body.amount, body.reason.strip())


def _balance_sheet_warnings(db: Session) -> list[dict]:
    """What the sheet cannot say about itself.

    Zero opening-balance rows is not zero stock. A shop that starts with stock on the shelves and never records the
    opening balance gets a sheet whose inventory line is only what it bought since - or, worse, negative, because the
    cost of goods sold was booked against an account nothing was ever put into. The sheet still balances, so nothing
    else warns: the warning has to be said here, with the number the shelves actually hold."""
    stock = inventory_cost_on_hand(db)
    if stock <= 0:
        return []
    opening = ledger.current_opening(db)
    opening_inventory = D(str(opening["amounts"].get(ledger.INVENTORY_ACCOUNT, 0))) if opening else D("0")
    if opening_inventory > 0:
        return []
    if opening:
        message_en = (f"The opening balances are recorded with zero inventory, but the shelves hold "
                      f"{money_float(stock):.2f} EGP of stock: this sheet is short by that much.")
        message_ar = (f"الرصيد الافتتاحي مسجّل بمخزون صفر، والرفوف فيها مخزون بتكلفة {money_float(stock):.2f} جنيه: "
                      f"الميزانية ناقصة بالمبلغ ده.")
    else:
        message_en = (f"There are no opening balances on the books and the shelves hold {money_float(stock):.2f} EGP "
                      f"of stock: this sheet counts only what was bought since, so it is short by that much.")
        message_ar = (f"مفيش رصيد افتتاحي مسجّل، والرفوف فيها مخزون بتكلفة {money_float(stock):.2f} جنيه: "
                      f"الميزانية بتحسب اللي اتشرى بعد كده بس، فهي ناقصة بالمبلغ ده.")
    return [{"code": "opening_inventory_missing", "severity": "warning",
             "message_en": message_en, "message_ar": message_ar,
             "inventory_value": money_float(stock), "opening_balances_recorded": bool(opening)}]


def balance_sheet_view(as_of: Optional[date], db: Session, current_user: User) -> dict:
    _owner(current_user)
    sheet = ledger.balance_sheet(db, as_of or clock.today())
    sheet["warnings"] = _balance_sheet_warnings(db)
    return sheet


def list_periods_view(db: Session, current_user: User) -> dict:
    _owner(current_user)
    return period_close.list_closes(db)


def close_period_flow(month: str, body: CloseIn, db: Session, current_user: User) -> dict:
    _owner_write(current_user)
    return period_close.close_month(db, current_user, month, body.note)


def reopen_period_flow(month: str, body: ReopenIn, db: Session, current_user: User) -> dict:
    _owner_write(current_user)
    return period_close.reopen_month(db, current_user, month, body.reason)


def cash_flow_view(date_from: date, date_to: date, branch_id: Optional[int], db: Session, current_user: User) -> dict:
    _check(db, current_user, date_from, date_to, branch_id)
    return ledger.cash_flow(db, date_from, date_to, branch_id)


def reconciliation_view(as_of: Optional[date], db: Session, current_user: User) -> dict:
    _owner(current_user)
    return ledger.reconciliation(db, as_of or clock.today())


def statutory_dues_view(db: Session, current_user: User) -> dict:
    """What is still owed to the insurance and tax authority per account, and the remittances already recorded."""
    _owner(current_user)
    return statutory_dues.view(db)


def record_settlement_flow(body: SettlementIn, db: Session, current_user: User) -> dict:
    """Record one payment to the authority: it closes 2200, 2210 and 2220 for what it actually paid, out of the drawer or
    the bank, and never touches the profit and loss."""
    _owner_write(current_user)
    return statutory_dues.record(db, body, current_user)
