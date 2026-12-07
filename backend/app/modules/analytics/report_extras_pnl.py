"""Profit and loss: the month's figures and the export behind the route.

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








def _pnl_numbers(db: Session, first: date, last: date, branch_id: Optional[int]) -> dict:
    lo = datetime.combine(first, datetime.min.time())
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time())
    # aggregate in SQL instead of loading every sale row of the month
    t = totals(sale_effects(db, lo, hi, branch_id))
    eq = db.query(Expense.category, func.coalesce(func.sum(Expense.amount), 0.0)).filter(
        Expense.expense_date >= first, Expense.expense_date <= last, Expense.category != "supplier_payment"
    )
    if branch_id:
        eq = eq.filter(Expense.branch_id == branch_id)
    invoices, revenue, cogs, tax = t["invoices"], t["revenue"], t["cogs"], t["tax"]
    refunded_count, refunded_total = t["refunded_count"], t["refund_total"] - t["refund_tax"]
    by_cat: dict[str, Decimal] = {cat: D(str(amt)) for cat, amt in eq.group_by(Expense.category).all()}
    salaries_net = by_cat.get("salaries", Decimal("0"))
    # A run's expense row is the net it paid out; the whole gross is the salary expense, because what the employee
    # never received (his insurance, his income tax, the advance installment deducted from him) was spent on his
    # behalf. The ledger books it the same way (finance/ledger.py), so both read the same gross for the month.
    withheld = withheld_total(withheld_parts(db, first, last, branch_id))
    by_cat["salaries"] = salaries_net + withheld
    # the employer's own insurance share is a cost of the month too: the ledger books it to 6150, so it belongs here
    employer = employer_insurance_total(employer_insurance_parts(db, first, last, branch_id))
    if employer:
        by_cat["employer_insurance"] = employer
    # stock lost by a manual adjustment or a stocktake: the ledger books it to 6900, so it is an expense of the month
    # here too, read from the same entries rather than counted a second time (#1561). Stock found on the shelf is a
    # negative loss and reduces the month's expenses, exactly as the ledger credits 6900.
    stock_loss = finance_ledger.stock_loss(db, first, last, branch_id)["net"]
    if stock_loss != Decimal("0"):
        by_cat["stock_loss"] = by_cat.get("stock_loss", Decimal("0")) + stock_loss
    gross = revenue - cogs
    variance = finance_ledger.drawer_variance(db, first, last, branch_id)
    # a drawer shortage is an expense of the month and an overage is income, exactly as the ledger books 6600, so the
    # expense list names it and the total carries it: closing a shift must not move the ledger without moving the P&L
    # (#1571). drawer_variance's net is signed as income (overage minus shortage), so the expense side is its negative,
    # the same way stock_loss above reads positive for a loss. The block below still splits it into shift and handover.
    if variance["net"] != Decimal("0"):
        by_cat["drawer_variance"] = by_cat.get("drawer_variance", Decimal("0")) - variance["net"]
    opex = sum(by_cat.values(), Decimal("0"))
    users = db.query(User).filter(User.is_active == True, or_(User.hire_date.is_(None), User.hire_date <= last))  # noqa: E712  (not hired yet: no payroll that month)
    if branch_id:
        users = users.filter(User.branch_id == branch_id)
    payroll_monthly = sum((D(u.salary or 0) for u in users.all()), Decimal("0"))
    # employees a payroll run already paid for this month are settled (see finance/payroll_paid.py)
    paid_rows, run_salaries = paid_payroll(db, first, last, branch_id)
    payroll_estimate = max(payroll_monthly - sum((sal for sal, _f, _l in paid_rows), Decimal("0")), Decimal("0"))
    # the estimate is compared with what was recorded as pay itself, not with the withheld liabilities on top of it
    payroll_unrecorded = max(payroll_estimate - max(salaries_net - run_salaries, Decimal("0")), Decimal("0"))
    return {
        "payroll_monthly": payroll_monthly, "payroll_unrecorded": payroll_unrecorded,
        # a drawer shortage is a cost of the month and an overage is income, exactly as the ledger books them
        "net_before_estimate": gross - opex,
        "drawer_variance": variance,
        "invoices": invoices, "revenue": revenue, "cogs": cogs, "gross": gross, "tax": tax,
        "opex_by_category": by_cat, "opex": opex, "net": gross - opex - payroll_unrecorded,
        "refunded_count": refunded_count, "refunded_total": refunded_total,
    }


def profit_loss(db: Session, month: Optional[str], branch_id: Optional[int], current_user: User) -> dict:
    _owner(current_user)
    check_branch(db, branch_id)
    first, last, label = _month_bounds(month)
    cur = _pnl_numbers(db, first, last, branch_id)
    pfirst = (first - timedelta(days=1)).replace(day=1)
    prev = _pnl_numbers(db, pfirst, first - timedelta(days=1), branch_id)

    payroll_monthly, payroll_unrecorded = cur["payroll_monthly"], cur["payroll_unrecorded"]

    def margin(profit: Decimal, revenue: Decimal) -> float:
        return float(pct_of(profit, revenue))

    return {
        "month": label, "branch_id": branch_id, "date_from": first.isoformat(), "date_to": last.isoformat(),
        "invoices": cur["invoices"],
        "revenue": money_float(cur["revenue"]), "cogs": money_float(cur["cogs"]),
        "gross_profit": money_float(cur["gross"]), "gross_margin_pct": margin(cur["gross"], cur["revenue"]),
        "expenses": [{"category": k, "amount": money_float(v)} for k, v in sorted(cur["opex_by_category"].items(), key=lambda kv: kv[1], reverse=True)],
        "total_expenses": money_float(cur["opex"]), "net_profit": money_float(cur["net"]),
        # its own line, not folded into expenses: the owner sees which drawer moved the profit
        "drawer_variance": {
            "shift_shortage": money_float(cur["drawer_variance"]["shift_shortage"]),
            "shift_overage": money_float(cur["drawer_variance"]["shift_overage"]),
            "handover_shortage": money_float(cur["drawer_variance"]["handover_shortage"]),
            "handover_overage": money_float(cur["drawer_variance"]["handover_overage"]),
            "net": money_float(cur["drawer_variance"]["net"]),
        },
        "net_margin_pct": margin(cur["net"], cur["revenue"]),
        "info": {
            "refunded_count": cur["refunded_count"], "refunded_total": money_float(cur["refunded_total"]),
            "tax_collected": money_float(cur["tax"]), "refunds_total": money_float(cur["refunded_total"]),
            "payroll_monthly_estimate": money_float(payroll_monthly), "payroll_not_recorded": money_float(payroll_unrecorded),
            "payroll_estimated": payroll_unrecorded > 0, "payroll_estimate_deducted": money_float(payroll_unrecorded),
            "net_profit_before_estimated_payroll": money_float(cur["net_before_estimate"]),
        },
        "previous": {
            "month": f"{pfirst.year:04d}-{pfirst.month:02d}", "revenue": money_float(prev["revenue"]),
            "gross_profit": money_float(prev["gross"]), "net_profit": money_float(prev["net"]),
            "revenue_change_pct": pct_change(cur["revenue"], prev["revenue"]),
            "gross_profit_change_pct": pct_change(cur["gross"], prev["gross"]),
            "net_profit_change_pct": pct_change(cur["net"], prev["net"]),
        },
    }


def profit_loss_export(db: Session, month: Optional[str], branch_id: Optional[int], fmt: str, lang: str, current_user: User) -> Response:
    d = profit_loss(db, month, branch_id, current_user)
    ar = lang == "ar"
    t = (lambda en, a: a if ar else en)
    # paper is Arabic-Indic, data is data: the PDF prints Arabic-Indic money, the xlsx keeps numeric cells
    m = (lambda x: document_money(x, lang)) if fmt == "pdf" else (lambda x: f"{x:.2f}")
    # a percentage is a printed figure too: ٣٦٫٥ on paper, 36.5 in the spreadsheet
    pct = ((lambda x: document_digits(f"{x:.1f}", lang).replace(".", "\u066b")) if fmt == "pdf"
           else (lambda x: f"{x:.1f}"))  # ١٧٫٨ on paper, 17.8 in the spreadsheet
    rows = [
        [t("Revenue (net of tax, after refunds)", "الإيرادات (بدون الضريبة، بعد المرتجعات)"), m(d["revenue"])],
        [t("Cost of goods sold", "تكلفة البضاعة المباعة"), m(d["cogs"])],
        [t("Gross profit", "إجمالي الربح"), m(d["gross_profit"])],
        [t("Gross margin %", "هامش الربح الإجمالي %"), pct(d["gross_margin_pct"])],
    ]
    # The drawer difference is one of the expense rows above (#1571), so it is not repeated on a line of its own: the
    # rows an accountant adds up have to land on the net profit printed at the bottom, and a second row for the same
    # money made them miss it by exactly the variance. The split lives inside the row's label instead, where it
    # explains the figure rather than adding to it.
    shortage = d["drawer_variance"]["shift_shortage"] + d["drawer_variance"]["handover_shortage"]
    overage = d["drawer_variance"]["shift_overage"] + d["drawer_variance"]["handover_overage"]

    def category_label(cat: str) -> str:
        label = EXPENSE_AR.get(cat, cat) if ar else EXPENSE_EN.get(cat, cat)
        if cat == "drawer_variance":
            if shortage:
                label += t(f" (shortage {shortage:.2f})", f" (عجز {shortage:.2f})")
            if overage:
                label += t(f" (overage {overage:.2f})", f" (زيادة {overage:.2f})")
        return label

    rows += [[f"  {category_label(e['category'])}", m(e["amount"])] for e in d["expenses"]]
    rows += [
        [t("Total operating expenses", "إجمالي المصروفات التشغيلية"), m(d["total_expenses"])],
        [t("Estimated payroll (not recorded as an expense yet), deducted", "مرتبات تقديرية (لم تسجل كمصروف) محسومة"), m(d["info"]["payroll_estimate_deducted"])],
    ]
    rows += [
        [t("Net profit", "صافي الربح"), m(d["net_profit"])],
        [t("Net margin %", "هامش صافي الربح %"), pct(d["net_margin_pct"])],
        [t("Tax collected (owed to the tax authority, not revenue)", "الضريبة المحصلة (مستحقة للدولة وليست إيرادا)"), m(d["info"]["tax_collected"])],
        [t("Info: refunds made this month (already taken out of revenue)", "معلومة: مرتجعات هذا الشهر (محسومة من الإيرادات)"), m(d["info"]["refunds_total"])],
    ]
    headers = [t("Item", "البند"), t("Amount (EGP)", "المبلغ (ج.م)")]
    stamp = document_datetime(clock.now(), lang)
    month_text = document_month(d["month"], lang) if ar else d["month"]
    title = f"فارما كور: الأرباح والخسائر {month_text}" if ar else f"PharmaCore Profit and Loss {month_text}"
    subtitle = f"تاريخ الإصدار: {stamp}" if ar else f"Generated on {stamp}"
    if fmt == "pdf":
        return Response(content=build_pdf_report(title, subtitle, headers, rows, lang=lang), media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=pharmacore_profit_loss_{d['month']}.pdf"})
    return Response(content=build_excel_report("الأرباح والخسائر" if ar else "profit_loss", headers, rows, lang=lang, money_cols=[1], text_cols=[0]),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename=pharmacore_profit_loss_{d['month']}.xlsx"})
