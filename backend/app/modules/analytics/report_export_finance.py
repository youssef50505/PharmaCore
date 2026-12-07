"""The money exports: the financial summary, purchases, purchases by supplier, and the supplier list.

Moved out of report_export.py without a change of behaviour. report_export imports these names back, so
anything that imported or patched them there still resolves.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.models import Expense, PurchaseOrder, Supplier
from app.modules.analytics import report_export_core
from app.modules.analytics.report_export_core import (
    ExportRequest, Sheet, _money, _open_range, _sum, ar_payment_terms, day_bounds,
)
from app.shared.services import D

def _financial_sheet(req: ExportRequest) -> Sheet:
    query = req.db.query(Expense).options(joinedload(Expense.branch)).filter(Expense.category != "supplier_payment")
    if req.branch_id:
        query = query.filter(Expense.branch_id == req.branch_id)
    period = ""
    if req.date_from or req.date_to:  # the export follows the period picked on screen (it used to ignore it)
        start, end = _open_range(req.date_from, req.date_to)
        query = query.filter(Expense.expense_date >= start, Expense.expense_date <= end)
        period = req.range_title(start, end)
    expenses = query.order_by(Expense.expense_date.desc(), Expense.id.desc()).all()
    rows = [
        [e.expense_date.isoformat(), req.name(e.branch), req.expense_category(e.category), e.description, req.value(e.payment_method), f"{e.amount:.2f}"]
        for e in expenses
    ]
    if expenses:
        # the sheet listed the expenses and stopped, so the owner had to add the column by hand to compare with the P&L;
        # every other list export ends with a TOTAL row
        rows.append([req.total_label(), "", "", "", "", _money(_sum(D(e.amount) for e in expenses))])
        # The P&L deducts payroll that is expected but not recorded as an expense yet, and this sheet cannot: the two
        # totals differ by design. Said under the total, so the owner comparing them does not read one as wrong.
        # Only with a total to sit under: an empty period keeps its "no records" row and nothing else.
        rows.append([req.pick("Recorded expenses only: the profit and loss report also deducts estimated payroll that is not recorded as an expense yet.",
                              "مصروفات مسجلة فقط: تقرير الأرباح والخسائر بيحسم كمان مرتبات تقديرية لم تسجل كمصروف بعد."),
                     "", "", "", "", ""])
    return Sheet(["Date", "Branch", "Category", "Description", "Method", "Amount (EGP)"], rows, money_cols=[5], text_cols=[0], period=period)


def _po_remaining(p: PurchaseOrder) -> Decimal:
    """What is still owed on a PO: received value (plus supplier VAT) less what was paid. A pending or
    cancelled PO owes nothing (the supplier balance and the payables aging leave it out too)."""
    if p.status not in ("received", "partial"):
        return Decimal("0")
    from app.modules.purchasing.purchases_service import po_owed_value
    return max(po_owed_value(p) - D(p.paid_amount), Decimal("0"))


def _purchases_sheet(req: ExportRequest) -> Sheet:
    query = (
        req.db.query(PurchaseOrder)
        .options(joinedload(PurchaseOrder.supplier), joinedload(PurchaseOrder.branch), joinedload(PurchaseOrder.items))
        .order_by(PurchaseOrder.created_at.desc())
    )
    if req.branch_id:
        query = query.filter(PurchaseOrder.branch_id == req.branch_id)
    period = ""
    if req.date_from or req.date_to:
        start, end = _open_range(req.date_from, req.date_to)
        lo, hi = day_bounds(start, end)
        query = query.filter(PurchaseOrder.created_at >= lo, PurchaseOrder.created_at < hi)
        period = req.range_title(start, end)
    rows = [
        [
            p.po_number,
            p.order_date.isoformat() if p.order_date else "",
            req.name(p.supplier),
            req.name(p.branch),
            req.value(p.status),
            f"{p.total_amount:.2f}",
            f"{p.paid_amount:.2f}",
            _money(_po_remaining(p)),
        ]
        for p in query.limit(report_export_core.SALES_EXPORT_CAP).all()
    ]
    count, total, paid = query.order_by(None).with_entities(
        func.count(PurchaseOrder.id), func.coalesce(func.sum(PurchaseOrder.total_amount), 0.0),
        func.coalesce(func.sum(PurchaseOrder.paid_amount), 0.0)).one()
    if count:
        owing = query.order_by(None).filter(PurchaseOrder.status.in_(["received", "partial"])).all()
        remaining = _sum(_po_remaining(p) for p in owing)
        rows.append([req.total_label(), f"{count} " + req.pick("orders", "أمر"), "", "", "",
                     _money(total), _money(paid), _money(remaining)])
        if count > report_export_core.SALES_EXPORT_CAP:
            rows.append([req.limited_note(count, "orders", "أمر")] + [""] * 7)
    headers = ["PO Number", "Order Date", "Supplier", "Branch", "Status", "Total (EGP)", "Paid (EGP)", "Remaining (EGP)"]
    return Sheet(headers, rows, money_cols=[5, 6, 7], text_cols=[0, 1], period=period)


def _purchases_by_supplier_sheet(req: ExportRequest) -> Sheet:
    """The per-supplier purchases report, taken from the report's own service so the sheet and the screen
    can never show different figures."""
    from app.modules.analytics.reports_service import purchases_by_supplier_report
    data = purchases_by_supplier_report(req.date_from, req.date_to, req.db, req.user)
    period = ""
    if req.date_from or req.date_to:
        start, end = _open_range(req.date_from, req.date_to)
        period = req.range_title(start, end)
    rows = [
        [(r["name_ar"] or r["name_en"]) if req.ar else r["name_en"], str(r["orders"]),
         _money(D(r["purchased"])), _money(D(r["paid"])), _money(D(r["balance_due"]))]
        for r in data["rows"]
    ]
    t = data["totals"]
    if data["rows"]:
        rows.append([req.total_label(), str(t["orders"]), _money(D(t["purchased"])), _money(D(t["paid"])),
                     _money(D(t["balance_due"]))])
    headers = ["Supplier", "Orders", "Purchased (EGP)", "Paid (EGP)", "Balance Due (EGP)"]
    return Sheet(headers, rows, money_cols=[2, 3, 4], text_cols=[0], period=period)


def _suppliers_sheet(req: ExportRequest) -> Sheet:
    rows = [[req.name(s), s.contact_person, s.phone, ar_payment_terms(s.payment_terms) if req.ar else s.payment_terms, f"{s.balance_due:.2f}"] for s in req.db.query(Supplier).all()]
    return Sheet(["Supplier", "Contact", "Phone", "Payment Terms", "Balance Due (EGP)"], rows, money_cols=[4], text_cols=[2])
