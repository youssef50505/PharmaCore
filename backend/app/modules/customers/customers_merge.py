"""Joining two cards of the same person (rules and transaction; HTTP routes are in `api/customers_api.py`).

A pharmacy ends up with the same customer twice: a mistyped number, a contact import, a cashier in a hurry.
Once the duplicate holds an invoice it cannot be deleted, so the two cards have to be joined instead. Joining
moves money and history, so it is the one customer action that is not a single click:

* admin only - the owner or an admin, nobody else;
* previewed first - the admin sees both cards and exactly what moves, and the merge carries the snapshot of
  that preview, so a card that changed in between is refused rather than merged blind;
* never automatic and never bulk - one source, one target, one call;
* audited with a full copy of both cards as they were, in a single line, naming who merged whom and when.
"""
import hashlib
import json
from typing import Optional

from sqlalchemy.orm import Session

from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import Customer, CustomerPayment, CustomerPolicy, HeldInvoice, PartyOpeningBalance, Sale, SaleReturn, User
from app.shared.services import D

MERGE_ROLES = ("owner", "admin")
_CARD_FIELDS = ("id", "name_en", "name_ar", "phone", "email", "address", "allergies", "chronic_conditions",
                "notes", "loyalty_points", "debt_balance", "credit_limit", "next_refill_date", "is_active",
                "created_at")


def _money(value) -> float:
    return round(float(D(value or 0)), 2)


def _stamp(value):
    """Dates go to text so the snapshot is stable JSON; everything else keeps its own type."""
    return value.isoformat() if hasattr(value, "isoformat") else value


def _require_admin(current_user: User) -> None:
    if getattr(current_user, "role", None) not in MERGE_ROLES:
        raise ApiError(403, "customer_merge_forbidden", "Only the owner or an admin can merge customer cards.")


def _card(db: Session, customer_id: int) -> Customer:
    cust = db.query(Customer).filter(Customer.id == customer_id).first()
    if not cust:
        raise ApiError(404, "customer_not_found", "Customer not found.")
    return cust


def _rows(db: Session, customer_id: int) -> dict:
    """The row ids that will move. They are part of the snapshot, so a payment taken in between shows up."""
    def ids(q):
        return sorted(int(i) for (i,) in q.all())

    return {
        "invoices": ids(db.query(Sale.id).filter(Sale.customer_id == customer_id)),
        "payments": ids(db.query(CustomerPayment.id).filter(CustomerPayment.customer_id == customer_id)),
        "policies": ids(db.query(CustomerPolicy.id).filter(CustomerPolicy.customer_id == customer_id)),
        "held": ids(db.query(HeldInvoice.id).filter(HeldInvoice.customer_id == customer_id)),
        "returns": ids(db.query(SaleReturn.id).filter(SaleReturn.customer_id == customer_id)),
        "opening": ids(db.query(PartyOpeningBalance.id).filter_by(kind="customer", party_id=customer_id)),
    }


def _card_copy(db: Session, cust: Customer) -> dict:
    out = {f: _stamp(getattr(cust, f, None)) for f in _CARD_FIELDS}
    out["debt_balance"] = _money(cust.debt_balance)
    out["credit_limit"] = None if cust.credit_limit is None else _money(cust.credit_limit)
    out["rows"] = _rows(db, cust.id)
    return out


def _snapshot(source: dict, target: dict) -> str:
    blob = json.dumps({"source": source, "target": target}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _plan(db: Session, source: Customer, target: Customer) -> dict:
    """What the merge would do, in the shape the admin reads before saying yes."""
    moves = _rows(db, source.id)
    debt = _money(target.debt_balance) + _money(source.debt_balance)
    points = int(target.loyalty_points or 0) + int(source.loyalty_points or 0)
    warnings = []
    if source.debt_balance and target.debt_balance:
        warnings.append("both cards owe money; the two balances are added together")
    if moves["opening"] and _rows(db, target.id)["opening"]:
        warnings.append("both cards have an opening balance; the two amounts are added into one row")
    if moves["held"]:
        warnings.append("the source card has a cart on hold; it moves to the card that stays")
    return {
        "moves": {k: len(v) for k, v in moves.items()},
        "after": {"debt": round(debt, 2), "points": points, "invoices": len(moves["invoices"])},
        "warnings": warnings,
    }


def preview(db: Session, current_user: User, source_id: int, target_id: int) -> dict:
    _require_admin(current_user)
    if source_id == target_id:
        raise ApiError(400, "customer_merge_same_card", "A card cannot be merged into itself.")
    source, target = _card(db, source_id), _card(db, target_id)
    for card, side in ((source, "source"), (target, "target")):
        if not card.is_active:
            raise ApiError(409, "customer_merge_inactive_card", f"The {side} card is inactive; there is nothing to join.")
    src_copy, tgt_copy = _card_copy(db, source), _card_copy(db, target)
    return {
        "source": src_copy,
        "target": tgt_copy,
        **_plan(db, source, target),
        "snapshot": _snapshot(src_copy, tgt_copy),
    }


def _merge_pair(db: Session, source_id: int, target_id: int) -> tuple[Customer, Customer]:
    """The two cards, locked for the write, and both still open."""
    source = db.query(Customer).filter(Customer.id == source_id).with_for_update().first()
    target = db.query(Customer).filter(Customer.id == target_id).with_for_update().first()
    if not source or not target:
        raise ApiError(404, "customer_not_found", "Customer not found.")
    for card, side in ((source, "source"), (target, "target")):
        if not card.is_active:
            raise ApiError(409, "customer_merge_inactive_card", f"The {side} card is inactive; there is nothing to join.")
    return source, target


def _move_rows(db: Session, source: Customer, target: Customer) -> None:
    """Everything that points at the duplicate now points at the card that stays."""
    db.query(Sale).filter(Sale.customer_id == source.id).update({Sale.customer_id: target.id}, synchronize_session=False)
    db.query(CustomerPayment).filter(CustomerPayment.customer_id == source.id).update(
        {CustomerPayment.customer_id: target.id}, synchronize_session=False)
    db.query(CustomerPolicy).filter(CustomerPolicy.customer_id == source.id).update(
        {CustomerPolicy.customer_id: target.id}, synchronize_session=False)
    db.query(HeldInvoice).filter(HeldInvoice.customer_id == source.id).update(
        {HeldInvoice.customer_id: target.id}, synchronize_session=False)
    # an invoice-less return that settled part of the balance belongs to the card that stays, or the statement
    # it explains would lose the line while the balance it lowered moved (#1711)
    db.query(SaleReturn).filter(SaleReturn.customer_id == source.id).update(
        {SaleReturn.customer_id: target.id}, synchronize_session=False)


def _merge_opening_balance(db: Session, source: Customer, target: Customer) -> None:
    """One opening balance per party: two become one, with the two amounts added."""
    src_open = db.query(PartyOpeningBalance).filter_by(kind="customer", party_id=source.id).first()
    if src_open is None:
        return
    tgt_open = db.query(PartyOpeningBalance).filter_by(kind="customer", party_id=target.id).first()
    if tgt_open is None:
        src_open.party_id = target.id
    else:
        tgt_open.amount = D(tgt_open.amount or 0) + D(src_open.amount or 0)
        db.delete(src_open)


def _merge_balances(source: Customer, target: Customer) -> None:
    """The money and the points move onto the card that stays, and the duplicate is retired."""
    target.debt_balance = D(target.debt_balance or 0) + D(source.debt_balance or 0)
    source.debt_balance = 0
    target.loyalty_points = int(target.loyalty_points or 0) + int(source.loyalty_points or 0)
    source.loyalty_points = 0
    # The duplicate is never deleted: it is set inactive, which takes it out of the list and leaves a
    # record of what it was, and every invoice it held is now on the card that stays.
    source.is_active = False


def _audit_merge(db: Session, current_user: User, source: Customer, target: Customer,
                 src_copy: dict, tgt_copy: dict, plan: dict) -> None:
    """One line, with a full copy of both cards as they were, naming who merged whom."""
    log_audit(
        db, "CUSTOMER_MERGED", "customer", str(source.id),
        json.dumps({"source": src_copy, "target": tgt_copy, "moved": plan,
                    "merged_by": getattr(current_user, "username", ""), "into": target.id},
                   ensure_ascii=False, default=str),
        user=current_user,
    )


def merge(db: Session, current_user: User, source_id: int, target_id: int, snapshot: str) -> dict:
    """Join `source_id` into `target_id`. The snapshot is the preview the admin read; anything else is refused."""
    _require_admin(current_user)
    if source_id == target_id:
        raise ApiError(400, "customer_merge_same_card", "A card cannot be merged into itself.")
    if not (snapshot or "").strip():
        raise ApiError(400, "customer_merge_preview_required",
                       "Preview the merge first; the merge carries the snapshot of what was previewed.")
    with WRITE_LOCK:
        source, target = _merge_pair(db, source_id, target_id)
        src_copy, tgt_copy = _card_copy(db, source), _card_copy(db, target)
        if _snapshot(src_copy, tgt_copy) != snapshot.strip():
            raise ApiError(409, "customer_merge_stale",
                           "One of the two cards changed after the preview. Preview the merge again.")
        plan = _plan(db, source, target)

        _move_rows(db, source, target)
        _merge_opening_balance(db, source, target)
        _merge_balances(source, target)
        _audit_merge(db, current_user, source, target, src_copy, tgt_copy, plan)
        db.commit()
    return {"status": "merged", "source_id": source_id, "target_id": target_id, "moved": plan["moves"],
            "after": plan["after"]}
