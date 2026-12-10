"""Owner-only ledger reads and the opening-balance / period-close writes, below the ledger router.

Moved verbatim from finance/api/ledger_api.py; the router keeps the routes and their docstrings.
"""
from datetime import date, timedelta
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from decimal import Decimal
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
    """The trial balance for a window, carried forward from the day before it (#2546).

    A period report used to start every account at zero, so a month-end trial balance showed the month's movement
    under the name of a balance and disagreed with the balance sheet for the same day. Each row now carries the
    brought-forward figure (`opening_balance`) beside the window's own movement (`debit`, `credit`, `period_balance`)
    and the balance it ends on (`balance`), and the report says which window it covers."""
    _check(db, current_user, date_from, date_to, branch_id)
    opening = ledger.opening_balances(db, date_from, branch_id)
    tb = ledger.trial_balance(ledger.journal(db, date_from, date_to, branch_id), opening)
    op = ledger.current_opening(db)
    return {"date_from": date_from.isoformat(), "date_to": date_to.isoformat(), "branch_id": branch_id,
            "opening_balances_recorded": bool(op), "opening_as_of": op["as_of"].isoformat() if op else None,
            "opening_included": bool(op) and not branch_id and date_from <= op["as_of"] <= date_to,
            "carried_forward": bool(opening),
            "carried_forward_from": (date_from - timedelta(days=1)).isoformat() if opening else None, **tb}


def recognised_opening_stock_view(as_of: Optional[date], db: Session, current_user: User) -> dict:
    """What the opening-stock rule booked: a medicine's first stock movement with no figure to state it, Dr 1200 / Cr
    3000. The owner can read the total and each line, and challenge any of it (#1689)."""
    _owner(current_user)
    items = ledger.recognised_opening_stock(db, as_of)
    total = sum((D(i["amount"]) for i in items), Decimal("0"))
    return {"as_of": (as_of or clock.today()).isoformat(), "count": len(items), "total": money_float(total),
            "items": items}


def get_stock_records_value(db: Session, current_user: User, as_of: date) -> dict:
    """What the item records say the shelf was worth at cost on `as_of` - information for the opening screen, nothing more.

    The source is the batch rows at cost, the same rows `1200` is compared against on the balance sheet (#2078), so
    the opening screen and the sheet cannot be reading two different things. `has_records` says whether there is
    anything to compare at all: a shop that has recorded no items yet has no figure, and saying 0.00 would state a
    shelf that was never counted (#1720). This endpoint reads and never writes: the figure the owner saves is the
    owner's to send."""
    _owner(current_user)
    detail = ledger.shelf_cost_value_at(db, as_of)
    # the rows are valued at the quantities they hold now, so the answer is a like-for-like comparison only on today's
    # date: an earlier date needs the quantity the row held then, which the rows do not carry
    return {"as_of": detail["as_of"], "stock_value": money_float(detail["value"]),
            "batch_rows": detail["batch_rows"], "unvalued_batches": detail["unvalued_batches"],
            "has_records": detail["batch_rows"] > 0, "comparable": as_of == clock.today()}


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


def _stock_figures(db: Session, as_of: date, sheet: dict) -> dict:
    """The stock line against the stock records, always stated, agreeing or not (#2078).

    `1200` is the ledger's copy of what the goods on the shelf cost - `shelf_cost_value` counts the batch rows, every
    status included - so the two figures carry one meaning and have to be equal. The page shows all three numbers every time:
    a difference under the tolerance is arithmetic, but a tolerance that hides the number is how 0.31 becomes 300
    over a year without anyone noticing, so `agrees` decides the colour and the figures are printed either way."""
    ledger_value = next((D(str(r["amount"])) for r in sheet.get("assets") or [] if r.get("code") == "1200"), D("0"))
    shelf = ledger.shelf_cost_value(db)
    gap = money_round(shelf - ledger_value)
    movements = ledger.stock_value_detail(db, as_of)  # the movement records, and what they could not price (#2542)
    return {"as_of": as_of.isoformat(), "account": "1200", "ledger_value": money_float(ledger_value),
            "shelf_value": money_float(shelf), "difference": money_float(gap),
            "tolerance": money_float(ledger.STOCK_GAP_TOLERANCE),
            "agrees": abs(gap) <= ledger.STOCK_GAP_TOLERANCE,
            "movements_value": money_float(movements["value"]),
            "unpriced_rows": movements["unpriced_rows"], "unpriced_quantity": movements["unpriced_quantity"]}


def _stock_warnings(db: Session, as_of: date, sheet: dict) -> list[dict]:
    """What the stock line cannot say about itself, when the difference is too large to be arithmetic (#2078).

    Severity follows the direction. A negative stock line, or more goods on the shelf than the books carry, is stock
    with no purchase behind it: an error, because it cannot be right. Books holding more than the shelf is a warning -
    the stock records may legitimately be ahead of a disposal that has not been booked yet."""
    figures = _stock_figures(db, as_of, sheet)
    ledger_value, shelf, gap = D(str(figures["ledger_value"])), D(str(figures["shelf_value"])), D(str(figures["difference"]))
    zero, tolerance = D("0"), ledger.STOCK_GAP_TOLERANCE
    # a movement with no stamp and no priced batch cannot be valued at all, and every figure on this page is short by
    # it: say how many rows and how many tablets, even when the two sides agree (#2542)
    unpriced = [{"code": "inventory_unpriced", "severity": "warning", **figures,
                 "message_en": (f"{figures['unpriced_rows']} stock movement(s), {figures['unpriced_quantity']} "
                                "tablet(s), carry no cost stamp and point at no priced batch, so the stock records "
                                "cannot value them and the figures above leave them out."),
                 "message_ar": (f"{figures['unpriced_rows']} حركة مخزون، {figures['unpriced_quantity']} حبة، ملهاش "
                                "سعر تكلفة ومش مربوطة بدفعة مسعّرة، فالسجلات مش قادرة تحسبهم والأرقام فوق مش "
                                "حاسباهم.")}] if figures["unpriced_rows"] else []
    if figures["agrees"] and ledger_value >= -tolerance:
        return unpriced  # the two agree to the piaster: arithmetic, not missing stock
    if ledger_value < -tolerance:
        return unpriced + [{"code": "inventory_negative", "severity": "error", **figures,
                     "message_en": (f"The stock line reads {money_float(ledger_value):,.2f} EGP, which is less than "
                                    f"nothing, while the stock records say the shelf is worth "
                                    f"{money_float(shelf):,.2f} EGP: {money_float(gap):,.2f} EGP of goods are on the "
                                    "shelf with no purchase behind them. Negative stock is not a figure a pharmacy can "
                                    "hold, so this sheet's assets are understated by at least that difference."),
                     "message_ar": (f"سطر المخزون بيقول {money_ar(ledger_value)} ج.م، وده أقل من صفر، والسجلات بتقول إن "
                                    f"الرف بيساوي {money_ar(shelf)} ج.م: يعني فيه {money_ar(gap)} ج.م بضاعة على الرف من "
                                    "غير قيد شراء. مخزون بالسالب مش رقم ممكن يكون موجود، فأصول الميزانية دي ناقصة بمقدار "
                                    "الفرق على الأقل.")}]
    if gap > zero:
        return unpriced + [{"code": "inventory_off_the_books", "severity": "error", **figures,
                     "message_en": (f"The stock records say the shelf is worth {money_float(shelf):,.2f} EGP and the "
                                    f"stock line carries {money_float(ledger_value):,.2f} EGP: {money_float(gap):,.2f} "
                                    "EGP of goods are on the shelf with no purchase behind them."),
                     "message_ar": (f"السجلات بتقول إن الرف بيساوي {money_ar(shelf)} ج.م، وسطر المخزون فيه "
                                    f"{money_ar(ledger_value)} ج.م: يعني فيه {money_ar(gap)} ج.م بضاعة على الرف من غير "
                                    "قيد شراء.")}]
    return unpriced + [{"code": "inventory_ahead_of_the_shelf", "severity": "warning", **figures,
             "message_en": (f"The stock line carries {money_float(ledger_value):,.2f} EGP and the stock records say "
                            f"the shelf is worth {money_float(shelf):,.2f} EGP: the books hold "
                            f"{money_float(-gap):,.2f} EGP of stock the records no longer show on the shelf."),
             "message_ar": (f"سطر المخزون فيه {money_ar(ledger_value)} ج.م، والسجلات بتقول إن الرف بيساوي "
                            f"{money_ar(shelf)} ج.م: الدفاتر فيها {money_ar(-gap)} ج.م بضاعة مش موجودة على الرف.")}]


def balance_sheet_view(as_of: Optional[date], db: Session, current_user: User) -> dict:
    _owner(current_user)
    day = as_of or clock.today()
    sheet = ledger.balance_sheet(db, day)
    sheet["stock_reconciliation"] = _stock_figures(db, day, sheet)
    sheet["warnings"] = _sheet_warnings(db, day) + _stock_warnings(db, day, sheet)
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
