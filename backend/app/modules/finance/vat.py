"""The VAT report's figures, worked out in one place.

A filed report must not move. These figures come from the sales, the refunds, the received purchase orders and the
supplier credit notes; a month the owner has closed keeps the figures it was closed with, and the live ones are
reported beside them as `after_close`, so a change shows up as a named difference instead of silently rewriting a
number that was already handed to the tax authority.

`period_close` stores these figures when the month is closed and `report_extras_service.vat_report` reads them back:
one calculation, so the screen, the paper and the stored close agree by construction.
"""
import calendar
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.monthcheck import check_year_month
from app.models import AccountingPeriodClose, MedicineBatch, PurchaseOrder, SupplierCreditNote
from app.modules.finance.accounting import sale_effects, totals
from app.modules.purchasing.purchases_service import po_tax_share
from app.shared.services import D, money_float

# what the close keeps of this report: the headline figures and the per-day table, so a closed month's report can be
# reproduced in full without the movements it was built from
SNAPSHOT_KEYS = ("taxable_sales", "refunded_sales", "net_taxable_sales", "tax_collected", "tax_refunded",
                 "net_tax_due", "input_vat_recorded", "input_vat", "net_vat_payable", "days")


def month_bounds(month: Optional[str]) -> tuple[date, date, str]:
    """(first day, last day, "YYYY-MM") of the month the report covers; the current month when none is named."""
    if month:
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ApiError(400, "month_invalid", "month must look like 2026-11")
        y, m = int(month[:4]), int(month[5:])
        try:
            check_year_month(y, m)
        except HTTPException:
            raise ApiError(400, "month_invalid", "month must look like 2026-11")
    else:
        t = clock.today()
        y, m = t.year, t.month
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1]), f"{y:04d}-{m:02d}"


def vat_figures(db: Session, month: Optional[str], branch_id: Optional[int] = None) -> dict:
    """Output VAT of a month for the tax return: taxable sales (net of tax), tax collected, tax given back on refunds
    (on the refund day, accounting.py) and the net tax due, with one row per day. Input VAT is the owner-entered tax on
    purchase orders received in the month (issue 242): `input_vat_recorded` says whether any was entered, `input_vat`
    is the total (booked like the ledger - capped at each order's received value) and `net_vat_payable` nets it against
    the output. `net_tax_due` stays the output-only figure it always was, so existing consumers are unchanged."""
    first, last, label = month_bounds(month)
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
            # the tax of the goods that arrived, the rule the ledger and the payable use (#1878)
            input_vat += po_tax_share(po)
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


def report_figures(db: Session, month: Optional[str], branch_id: Optional[int] = None) -> dict:
    """The figures the report shows: a closed month reports what it was closed with, and the live figures ride along
    as `after_close` when they now say something else.

    A month is closed for a whole pharmacy, so a branch's view of it has nothing stored to read: it stays live and says
    so. A month closed before this snapshot existed also stays live - there is nothing to read - and the close row is
    the place that says which months those are."""
    live = vat_figures(db, month, branch_id)
    if branch_id is not None:
        return live
    row = db.query(AccountingPeriodClose).filter(AccountingPeriodClose.month == live["month"]).first()
    stored = (json.loads(row.summary) if row and row.summary else {}).get("vat") if row else None
    if not stored:
        return live
    out = dict(live)
    out.update({k: stored[k] for k in SNAPSHOT_KEYS if k in stored})
    out["closed"] = True
    out["closed_at"] = row.closed_at.isoformat() if row.closed_at else None
    after = {}
    for k in SNAPSHOT_KEYS:
        if k == "days" or k not in stored or not isinstance(stored[k], (int, float)) or isinstance(stored[k], bool):
            continue
        delta = D(str(live[k])) - D(str(stored[k]))
        if delta:
            after[k] = money_float(delta)
    # named differences only: a closed month whose live figures still agree says nothing extra
    out["after_close"] = after
    return out
