"""Per-supplier books for the analytics reports: what each supplier sold us and what was paid.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import date, datetime
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from decimal import Decimal
from app.models import PurchaseOrder, Supplier, SupplierPayment
from app.shared.services import D, money_float


def _supplier_book(books: dict, supplier_id) -> dict:
    """The per-supplier running totals, created on first sight of that supplier."""
    return books.setdefault(supplier_id, {"supplier_id": supplier_id, "orders": 0, "purchased": Decimal("0"), "paid": Decimal("0")})

def _supplier_books(db: Session, d_start: date, d_end: date, lo: datetime, hi: datetime) -> dict:
    """What each supplier sold us and was paid in the period, on the supplier statement's basis."""
    from app.modules.purchasing.purchases_service import po_owed_value

    books: dict = {}
    # purchased: only goods actually received (a pending or cancelled order buys nothing), valued the way the
    # statement values it, on the day the order was placed
    for po in (db.query(PurchaseOrder).options(joinedload(PurchaseOrder.items))
               .filter(PurchaseOrder.status.in_(("received", "partial"))).all()):
        day = po.order_date or (po.created_at.date() if po.created_at else None)
        if day is None or day < d_start or day > d_end:
            continue
        b = _supplier_book(books, po.supplier_id)
        b["orders"] += 1
        b["purchased"] += po_owed_value(po)

    for amount, sid in (db.query(SupplierPayment.amount, SupplierPayment.supplier_id)
                        .filter(SupplierPayment.paid_at >= lo, SupplierPayment.paid_at < hi).all()):
        _supplier_book(books, sid)["paid"] += D(amount or 0)
    return books

def _supplier_rows(db: Session, books: dict) -> list[dict]:
    """One row per supplier with a purchase or a payment, largest purchased first, with its balance now."""
    ids = list(books)
    sups: dict = {}
    for i in range(0, len(ids), 500):
        sups.update({s.id: s for s in db.query(Supplier).filter(Supplier.id.in_(ids[i:i + 500])).all()})
    rows = []
    for sid, b in books.items():
        s = sups.get(sid)
        rows.append({
            "supplier_id": sid,
            "name_en": s.name_en if s else "",
            "name_ar": (s.name_ar or s.name_en) if s else "",
            "orders": b["orders"],
            "purchased": money_float(b["purchased"]),
            "paid": money_float(b["paid"]),
            "net_movement": money_float(b["purchased"] - b["paid"]),
            "balance_due": money_float(D(s.balance_due)) if s else 0.0,
        })
    rows.sort(key=lambda r: (-D(r["purchased"]), r["supplier_id"]))
    return rows

def _supplier_totals(rows: list[dict]) -> dict:
    """Column totals over the supplier rows."""
    return {"suppliers": len(rows), "orders": sum(r["orders"] for r in rows),
            "purchased": money_float(sum((D(r["purchased"]) for r in rows), Decimal("0"))),
            "paid": money_float(sum((D(r["paid"]) for r in rows), Decimal("0"))),
            "balance_due": money_float(sum((D(r["balance_due"]) for r in rows), Decimal("0")))}
