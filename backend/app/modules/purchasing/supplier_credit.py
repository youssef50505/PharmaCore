"""Supplier credit carried forward.

A return to a supplier creates a credit note. The part of it that is bigger than what we owe stays on the note
(`amount - applied_amount`) and is our credit with that supplier. Nothing new is stored: the credit is the sum of
those unapplied parts, so no migration is needed and old notes count too.

When a receipt adds to what we owe, the oldest unapplied credit is used first. If a received order is later
cancelled and the balance would go below zero, the credit it had used is given back (newest use first).
"""
from decimal import Decimal

from sqlalchemy.orm import Session

from app.models import Supplier, SupplierCreditNote
from app.shared.services import D, money_float, money_round

ZERO = Decimal("0")


def _notes(db: Session, supplier_id: int):
    return db.query(SupplierCreditNote).filter(SupplierCreditNote.supplier_id == supplier_id)


def unapplied_credit(db: Session, supplier_id: int) -> Decimal:
    total = ZERO
    for n in _notes(db, supplier_id).all():
        left = D(n.amount) + D(getattr(n, "tax_amount", 0) or 0) - D(n.applied_amount)
        if left > ZERO:
            total += left
    return money_round(total)


def unapplied_credit_by_supplier(db: Session) -> dict[int, Decimal]:
    """Every supplier's unapplied credit, in one read.

    The payables reports need each supplier's net position (what we owe less what the supplier owes us), and asking
    `unapplied_credit` per supplier turns one report into one query per row (#2082)."""
    per_supplier: dict[int, Decimal] = {}
    for n in db.query(SupplierCreditNote).all():
        left = D(n.amount) + D(getattr(n, "tax_amount", 0) or 0) - D(n.applied_amount)
        if left > ZERO:
            per_supplier[n.supplier_id] = per_supplier.get(n.supplier_id, ZERO) + left
    return {k: money_round(v) for k, v in per_supplier.items()}


def unapplied_credit_total(db: Session) -> Decimal:
    """Every supplier's unapplied credit added up, in one read (the sum of `unapplied_credit` over all suppliers)."""
    return sum(unapplied_credit_by_supplier(db).values(), ZERO)


def use_credit_for_balance(db: Session, sup: Supplier) -> Decimal:
    """Take unapplied credit off the balance we owe. Returns the amount used. Caller commits."""
    bal = D(sup.balance_due)
    if bal <= ZERO:
        return ZERO
    used = ZERO
    for n in _notes(db, sup.id).order_by(SupplierCreditNote.created_at.asc(), SupplierCreditNote.id.asc()).all():
        if used >= bal:
            break
        left = D(n.amount) + D(getattr(n, "tax_amount", 0) or 0) - D(n.applied_amount)
        if left <= ZERO:
            continue
        take = min(left, bal - used)
        n.applied_amount = money_float(D(n.applied_amount) + take)
        used += take
    sup.balance_due = money_float(bal - used)
    return money_round(used)


def give_back_credit(db: Session, supplier_id: int, amount: Decimal) -> Decimal:
    """Make `amount` of used credit available again (newest notes first). Returns what was given back."""
    left = money_round(amount)
    back = ZERO
    if left <= ZERO:
        return ZERO
    for n in _notes(db, supplier_id).order_by(SupplierCreditNote.created_at.desc(), SupplierCreditNote.id.desc()).all():
        if left <= ZERO:
            break
        applied = D(n.applied_amount)
        if applied <= ZERO:
            continue
        give = min(applied, left)
        n.applied_amount = money_float(applied - give)
        left -= give
        back += give
    return money_round(back)
