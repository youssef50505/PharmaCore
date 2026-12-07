"""The VAT report: output tax, input tax and what is due for the month.

Moved out of report_extras_service.py without a change of behaviour. The service imports these names back,
so anything that imported or patched them there still resolves.
"""
import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from fastapi.responses import Response
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.modules.analytics.report_export import pct_of
from app.modules.analytics.report_extras_core import EXPENSE_AR, EXPENSE_EN, _month_bounds, _owner
from app.core.monthcheck import check_year_month
from app.modules.finance.payroll_paid import (employer_insurance_parts, employer_insurance_total, paid_payroll,
                                                  withheld_parts, withheld_total)
from app.modules.finance import ledger as finance_ledger
from app.modules.finance.accounting import pct_change, sale_effects, totals
from app.core.errors import ApiError
from app.models import (Expense, Medicine, MedicineBatch, PurchaseOrder, Sale, SaleItem, SaleReturnItem, Shift,
                            ShiftHandover, SupplierCreditNote, User)
from app.core.permissions import can_see_profit, effective_roles
from app.shared.services import D, build_excel_report, build_pdf_report, money_float, money_round, tablets_per_box_expr
from app.core import clock
from app.modules.analytics.reports_service import check_branch
from app.modules.analytics.report_export import AR_EXPENSE_CATEGORY, EN_EXPENSE_CATEGORY
from app.shared.print_format import document_datetime, document_digits, document_money, document_month








def vat_report(db: Session, month: Optional[str], branch_id: Optional[int], current_user: User) -> dict:
    """Output VAT of a month for the tax return: taxable sales (net of tax), tax collected, tax given back on refunds
    (on the refund day, accounting.py) and the net tax due, with one row per day. Input VAT is the owner-entered tax on
    purchase orders received in the month (issue 242): `input_vat_recorded` says whether any was entered, `input_vat`
    is the total (booked like the ledger - capped at each order's received value) and `net_vat_payable` nets it against
    the output. `net_tax_due` stays the output-only figure it always was, so existing consumers are unchanged."""
    _owner(current_user)
    check_branch(db, branch_id)
    first, last, label = _month_bounds(month)
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    rows = sale_effects(db, lo, hi, branch_id, by_day=True)
    t = totals(rows)
    by_day: dict = {}
    for r in rows:
        by_day.setdefault(r["day"], []).append(r)
    days = []
    for d in sorted(by_day):
        dt = totals(by_day[d])
        days.append({"date": d.isoformat(), "taxable_sales": money_float(dt["sales_total"] - dt["sales_tax"]),
                     "tax_collected": money_float(dt["sales_tax"]), "tax_refunded": money_float(dt["refund_tax"]),
                     "net_tax": money_float(dt["tax"])})
    # input VAT: same source and day rule as the ledger's "Goods received" entry (finance/ledger.py)
    input_vat = Decimal("0")
    pq = db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(("received", "partial")))
    if branch_id:
        pq = pq.filter(PurchaseOrder.branch_id == branch_id)
    for po in pq.all():
        day = po.received_date or po.order_date
        if day and first <= day <= last and po.tax_amount:
            input_vat += D(po.tax_amount)
    # goods that went back to the supplier took their share of that tax with them: the credit note carries it and the
    # payable drops by it, so it is no longer input VAT this pharmacy paid. A note belongs to the branch of the batch
    # it took the stock from, the same rule the ledger uses, or one branch's return would net off another's order.
    input_vat_gross = input_vat
    for n in db.query(SupplierCreditNote).all():
        day = n.created_at.date() if n.created_at else None
        if not (day and first <= day <= last and n.tax_amount):
            continue
        if branch_id:
            # the batch's branch; an older note with no batch falls back to its order's branch (see ledger._note_branch)
            branch_of_note = None
            if n.batch_id:
                b = db.query(MedicineBatch).filter(MedicineBatch.id == n.batch_id).first()
                branch_of_note = b.branch_id if b else None
            if branch_of_note is None and n.purchase_order_id:
                po = db.query(PurchaseOrder).filter(PurchaseOrder.id == n.purchase_order_id).first()
                branch_of_note = po.branch_id if po else None
            if branch_of_note != branch_id:
                continue
        input_vat -= D(n.tax_amount)
    days_total = money_float(input_vat)
    return {
        "month": label, "branch_id": branch_id, "date_from": first.isoformat(), "date_to": last.isoformat(),
        "taxable_sales": money_float(t["sales_total"] - t["sales_tax"]),
        "refunded_sales": money_float(t["refund_total"] - t["refund_tax"]),
        "net_taxable_sales": money_float(t["revenue"]),
        "tax_collected": money_float(t["sales_tax"]), "tax_refunded": money_float(t["refund_tax"]),
        "net_tax_due": money_float(t["tax"]), # "recorded" is about what was entered, not what is left: an order whose goods all came back still had its tax
        # entered, and saying otherwise would read as "nobody filled this in"
        "input_vat_recorded": input_vat_gross > 0, "input_vat": days_total,
        "net_vat_payable": money_float(t["tax"] - input_vat), "days": days,
    }
