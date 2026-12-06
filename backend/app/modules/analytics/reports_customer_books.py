"""Per-customer books for the analytics reports: what each customer bought and what came back.

Moved out of reports_service.py without a change of behaviour. The service imports these names back, so
anything that imported or patched them on the service still resolves.
"""
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Customer, Sale, SaleReturn, StockMovement
from app.shared.services import D, money_float


def _net_of_tax(total, tax) -> Decimal:
    """Revenue without the tax the shop only collects."""
    return D(total or 0) - D(tax or 0)


def _customer_book(books: dict, customer_id) -> dict:
    """The per-customer running totals, created on first sight of that customer."""
    return books.setdefault(customer_id, {"customer_id": customer_id, "invoices": 0, "refunded_invoices": 0,
                                          "revenue": Decimal("0"), "last_purchase": None})


def _customer_sale_books(db: Session, lo: datetime, hi: datetime, branch_id: Optional[int]) -> dict:
    """Invoices sold in the window, per customer: count, revenue net of tax and the last purchase."""
    books: dict = {}
    q = (db.query(Sale.customer_id, func.count(Sale.id), func.sum(Sale.total_amount), func.sum(Sale.tax_amount),
                  func.max(Sale.created_at))
         .filter(Sale.status.in_(("completed", "refunded")), Sale.created_at >= lo, Sale.created_at < hi))
    if branch_id:
        q = q.filter(Sale.branch_id == branch_id)
    for cid, n, total, tax, last in q.group_by(Sale.customer_id).all():
        b = _customer_book(books, cid)
        b["invoices"] += int(n or 0)
        b["revenue"] += _net_of_tax(total, tax)
        b["last_purchase"] = last
    return books


def _subtract_whole_invoice_refunds(db: Session, books: dict, lo: datetime, hi: datetime, branch_id: Optional[int]) -> None:
    """Invoices refunded in full in the window: the whole invoice comes back off that customer's revenue."""
    first_refund = (db.query(StockMovement.reference_id.label("sale_id"), func.min(StockMovement.created_at).label("at"))
                    .filter(StockMovement.reference_type == "REFUND").group_by(StockMovement.reference_id).subquery())
    day = func.coalesce(first_refund.c.at, Sale.created_at)
    rq = (db.query(Sale.customer_id, Sale.total_amount, Sale.tax_amount, Sale.created_at)
          .outerjoin(first_refund, first_refund.c.sale_id == Sale.id)
          .filter(Sale.status == "refunded", day >= lo, day < hi)
          .filter(~db.query(SaleReturn.id).filter(SaleReturn.sale_id == Sale.id).exists()))
    if branch_id:
        rq = rq.filter(Sale.branch_id == branch_id)
    for cid, total, tax, sold_at in rq.all():
        b = _customer_book(books, cid)
        # The revenue follows the refund day (that is when the money went back), but the invoice COUNT counts
        # invoices sold in the window: subtracting one sold before it is how a customer read -1 invoices and the
        # period total dropped below the invoices actually sold (issue #1195).
        if lo <= sold_at < hi:
            b["refunded_invoices"] += 1
        b["revenue"] -= _net_of_tax(total, tax)


def _subtract_return_refunds(db: Session, books: dict, lo: datetime, hi: datetime, branch_id: Optional[int]) -> None:
    """A return on an invoice: what went back out, minus the returned share of the tax."""
    sq = (db.query(Sale.customer_id, SaleReturn.refund_amount, Sale.total_amount, Sale.tax_amount)
          .join(Sale, Sale.id == SaleReturn.sale_id)
          .filter(SaleReturn.created_at >= lo, SaleReturn.created_at < hi))
    if branch_id:
        sq = sq.filter(SaleReturn.branch_id == branch_id)
    for cid, amount, total, tax in sq.all():
        returned_tax = D(tax or 0) * D(amount or 0) / D(total) if D(total or 0) > 0 else Decimal("0")
        _customer_book(books, cid)["revenue"] -= D(amount or 0) - returned_tax


def _customer_rows(db: Session, books: dict) -> list[dict]:
    """One row per customer with a sale or a refund, walk-ins as their own row, highest revenue first."""
    ids = [c for c in books if c is not None]
    customers = {}
    for i in range(0, len(ids), 500):
        customers.update({c.id: c for c in db.query(Customer).filter(Customer.id.in_(ids[i:i + 500])).all()})
    rows = []
    for cid, b in books.items():
        c = customers.get(cid)
        rows.append({
            "customer_id": cid,
            "name_en": c.name_en if c else "Walk-in",
            "name_ar": (c.name_ar or c.name_en) if c else "بدون عميل",
            "phone": c.phone if c else "",
            "invoices": b["invoices"] - b["refunded_invoices"],  # an invoice refunded in full is not a sale any more
            "revenue": money_float(b["revenue"]),
            "debt_balance": money_float(D(c.debt_balance)) if c else 0.0,
            "last_purchase": b["last_purchase"].isoformat() if b["last_purchase"] else None,
        })
    rows.sort(key=lambda r: (-D(r["revenue"]), r["customer_id"] or 0))
    return rows


def _customer_totals(rows: list[dict], books: dict) -> dict:
    """Column totals over the customer rows."""
    return {"customers": len([r for r in rows if r["customer_id"] is not None]),
            "invoices": sum(r["invoices"] for r in rows),  # same rule as the ledger: a fully refunded invoice is not counted
            "refunded_invoices": sum(b["refunded_invoices"] for b in books.values()),
            "revenue": money_float(sum((D(r["revenue"]) for r in rows), Decimal("0")))}
