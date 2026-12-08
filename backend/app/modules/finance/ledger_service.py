"""Owner-only ledger reads and the opening-balance / period-close writes, below the ledger router.

Moved verbatim from finance/api/ledger_api.py; the router keeps the routes and their docstrings.
"""
from datetime import date, timedelta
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
from app.shared.services import D, money_ar, money_float, money_round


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


def _opening_out(op: Optional[dict], db: Session) -> dict:
    if not op:
        return {"recorded": False}
    a = op["amounts"]
    entered = money_round(D(a.get("1200", 0)))
    stock_value = ledger.stock_value_at(db, op["as_of"])  # the records at the opening date: the figure plus that day's movements
    before = ledger.stock_value_at(db, op["as_of"] - timedelta(days=1))  # what the records already carried before it
    return {"recorded": True, "version": op["version"], "as_of": op["as_of"].isoformat(), "note": op["note"],
            "cash": money_float(a.get("1000", 0)), "bank": money_float(a.get("1010", 0)),
            "inventory": money_float(entered), "receivables": money_float(a.get("1100", 0)),
            "insurance_receivables": money_float(a.get("1110", 0)), "payables": money_float(a.get("2000", 0)),
            # the stock figure is the opening balance of the stock records, not a separate entry beside them: 1200
            # carries the records, so a purchase or an import after the opening date adds to the figure instead of
            # being counted on top of it (#1516)
            "inventory_review": {
                "counts_as_entry": True,
                "entered": money_float(entered),
                "stock_value": money_float(stock_value),
                "difference": money_float(money_round(entered - stock_value)),
                "records_before_opening": money_float(before),
                # the owner has to know the next step, not only that the figure was accepted: the value is in the
                # records and the item quantities are still zero until someone counts the shelf (#1516)
                "next_step_ar": (f"رصيد الافتتاح {money_ar(entered)} ج.م مسجل كقيمة. الكميات في الأصناف لسه "
                                 "صفر لحد ما تعمل جرد. اعمل جرد بالأصناف لتوزيع الرقم على الرف."),
                "next_step_en": (f"The opening figure of {money_float(entered):,.2f} EGP is recorded as a value. The item "
                                 "quantities are still zero until a count is made. Count the shelf by item to spread the "
                                 "figure over the stock."),
                "what_to_do_ar": f"الرقم ده بقى رصيد الافتتاح بتاع سجلات المخزون، و{ledger.ACCOUNTS['1200'][0]} بيتقرا "
                                 "من السجلات: أي حركة بعد تاريخ الافتتاح بتتضاف عليه. لو سجلات المخزون كان فيها حركة "
                                 "قبل تاريخ الافتتاح، التحذير بيظهر على الميزانية والتقارير — اعمل جرد وصحح الكميات، "
                                 "أو صحح الرقم.",
                "what_to_do_en": "This figure is the opening balance of the stock records, and inventory is read from "
                                 "those records: every movement after the opening date adds to it. When the records "
                                 "already carried stock before the opening date, the balance sheet and the reports say "
                                 "so - count the shelf and correct the quantities, or correct the figure.",
                "fix_in": "stocktake",
            }}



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


def recognised_opening_stock_view(as_of: Optional[date], db: Session, current_user: User) -> dict:
    """What the opening-stock rule booked: a medicine's first stock movement with no figure to state it, Dr 1200 / Cr
    3000. The owner can read the total and each line, and challenge any of it (#1689)."""
    _owner(current_user)
    items = ledger.recognised_opening_stock(db, as_of)
    total = sum((D(i["amount"]) for i in items), Decimal("0"))
    return {"as_of": (as_of or clock.today()).isoformat(), "count": len(items), "total": money_float(total),
            "items": items}


def get_opening_balances_view(db: Session, current_user: User) -> dict:
    _owner(current_user)
    return _opening_out(ledger.current_opening(db), db)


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
    return _opening_out(ledger.current_opening(db), db)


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


def _sheet_warnings(db: Session, as_of: date) -> list[dict]:
    """What the sheet cannot say about itself.

    A sheet dated before the opening balances is a sheet of the records only: the cash, the stock and the debts the
    shop began with are not on it, because the snapshot had not been taken yet. It is not empty - the records of those
    days are on it - but an owner reading it needs to know which of the two sheets he is holding."""
    opening = ledger.current_opening(db)
    if not opening or as_of >= opening["as_of"]:
        return []
    return [{"code": "as_of_before_opening", "severity": "warning",
             "message_en": (f"This sheet is dated {as_of.isoformat()}, before the opening balances of "
                            f"{opening['as_of'].isoformat()}: it shows the records booked up to that day and leaves "
                            f"the opening snapshot out."),
             "message_ar": (f"الميزانية بتاريخ {as_of.isoformat()}، قبل الرصيد الافتتاحي بتاريخ "
                            f"{opening['as_of'].isoformat()}: بتعرض القيود المسجّلة لحد اليوم ده وبتستثني الرصيد "
                            f"الافتتاحي."),
             "opening_as_of": opening["as_of"].isoformat()}]


def balance_sheet_view(as_of: Optional[date], db: Session, current_user: User) -> dict:
    _owner(current_user)
    sheet = ledger.balance_sheet(db, as_of or clock.today())
    sheet["warnings"] = _sheet_warnings(db, as_of or clock.today())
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
