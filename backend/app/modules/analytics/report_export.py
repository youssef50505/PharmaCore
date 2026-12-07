"""Report exports (PDF and Excel): one small builder per report type.

Each builder turns a request into a `Sheet` (headers, rows, column kinds). `finish_sheet` adds the
Arabic headers, the empty-report row and the title; the router only checks access and renders the file.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Callable, Optional

from app.core.errors import ApiError
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.modules.platform.alerts import visible_notifications
from app.models import (Expense, Medicine, MedicineBatch, Notification, PurchaseOrder, Sale, SaleReturn, Supplier, User)
from app.core.permissions import can_see_profit
from app.modules.finance.accounting import return_profit_effects, returned_profit_by_sale, sale_effects, totals as acct_totals
from app.shared.print_format import (
    document_date,
    document_datetime,
    document_digits,
    document_money,
    document_month,
)
from app.shared.services import D, money_float, tablets_per_box_expr

from app.modules.analytics import report_export_core
from app.modules.analytics.report_export_core import (  # noqa: F401  moved out; the names stay importable from here
    check_report_dates, report_period, day_bounds, _AR_HEADERS, _AR_TITLES,
    _AR_NOTIF_CATEGORY, _AR_SEVERITY, _AR_VALUES, AR_EXPENSE_CATEGORY, EN_EXPENSE_CATEGORY,
    AR_MEDICINE_CATEGORY, _AR_DAYS, _AR_SHIFT_NAMES, ar_weekdays, ar_payment_terms, ar_shift_schedule, Sheet,
    ExportRequest, _open_range, _money, _sum, pct_of, _pct
)



from app.modules.analytics.report_export_ops import (  # noqa: F401  moved out; the names stay importable from here
    _rota_cells, _attendance_sheet, _notifications_sheet, _daily_profit_sheet, _payables_aging_sheet,
)



from app.modules.analytics.report_export_sales import (  # noqa: F401  moved out; the names stay importable from here
    _append_totals_rows, _sales_by_customer_sheet, _sales_by_medicine_sheet, _sales_query, _sales_rows, _sales_sheet,
    _without_profit,
)



from app.modules.analytics.report_export_stock import (  # noqa: F401  moved out; the names stay importable from here
    _inventory_sheet, _low_stock_sheet, _near_days, _expired_sheet, _expiry_action_sheet,
)



from app.modules.analytics.report_export_finance import (  # noqa: F401  moved out; the names stay importable from here
    _financial_sheet, _po_remaining, _purchases_sheet, _purchases_by_supplier_sheet, _suppliers_sheet,
)



SHEET_BUILDERS: dict[str, Callable[[ExportRequest], Sheet]] = {
    "attendance": _attendance_sheet,
    "notifications": _notifications_sheet,
    "daily_profit": _daily_profit_sheet,
    "payables_aging": _payables_aging_sheet,
    "sales": _sales_sheet,
    "sales_by_medicine": _sales_by_medicine_sheet,
    "expiry_action": _expiry_action_sheet,
    "sales_by_customer": _sales_by_customer_sheet,
    "inventory": _inventory_sheet,
    "low_stock": _low_stock_sheet,
    "expired": _expired_sheet,
    "financial": _financial_sheet,
    "purchases": _purchases_sheet,
    "purchases_by_supplier": _purchases_by_supplier_sheet,
    "suppliers": _suppliers_sheet,
}


def build_sheet(report_type: str, req: ExportRequest) -> Sheet:
    return SHEET_BUILDERS[report_type](req)


_ISO_DAY = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_ISO_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?")
# a figure cell: digits with the separators a figure uses, or a clock time or a shift range (09:00 - 17:00).
# A cell holding a letter (a name, a code, a note) is never a figure and is left as stored.
_PAPER_FIGURE = re.compile(r"^[+-]?[0-9\u0660-\u0669][0-9\u0660-\u0669.,\u066c\u066b]*\s*%?$"
                           r"|^[0-9\u0660-\u0669][0-9\u0660-\u0669:.\-\u2013/() ]*$")
# a clock time, wherever it sits: 09:00, 17:30:00. A bare run of digits is not this, so a barcode, a phone number
# and a batch number are codes and print as stored.
_CLOCK = re.compile(r"(?<![0-9])[0-9\u0660-\u0669]{1,2}:[0-9\u0660-\u0669]{2}(:[0-9\u0660-\u0669]{2})?(?![0-9])")
_ISO_MONTH = re.compile(r"\b(\d{4})-(\d{2})\b")


def period_text(period: str, ar: bool) -> str:
    """A period a person reads: ٠١/١١/٢٠٢٦ إلى ٣٠/١١/٢٠٢٦, and ١٢/٢٠٢٦ for a month - never an ISO range in Arabic."""
    if not period:
        return period
    lang = "ar" if ar else "en"
    text = _ISO_DAY.sub(lambda m: document_date(date(int(m.group(1)), int(m.group(2)), int(m.group(3))), lang), period)
    return _ISO_MONTH.sub(lambda m: document_month(f"{m.group(1)}-{m.group(2)}", lang), text)


def _paper_money(value, ar: bool) -> str:
    """A money cell as paper prints it. A cell the formatter cannot read (a dash, a note) is left exactly as it is."""
    text = str(value).strip()
    if not text:
        return text
    try:
        body = document_money(text.replace(",", ""), "ar" if ar else "en")
    except (InvalidOperation, ValueError):
        return str(value)
    return f"+{body}" if text.startswith("+") else body


def _paper_figure(text: str) -> str:
    """A figure as paper prints it: Arabic-Indic digits, and U+066B where the cell holds a decimal number. A clock
    time keeps its colon."""
    return document_digits(text, "ar").replace(".", "\u066b")


def paper_rows(sheet: Sheet, ar: bool) -> list[list]:
    """The rows as paper prints them: money in the money columns, a percentage and a date column in the reader's form.
    The xlsx keeps the rows as built, because it turns the money columns into real numbers."""
    if not ar:
        return sheet.rows
    pct_cols = {i for i, h in enumerate(sheet.headers) if "%" in h}
    text_cols = set(sheet.text_cols)
    out = []
    for row in sheet.rows:
        cells = list(row)
        for c, cell in enumerate(cells):
            if c in sheet.money_cols:
                cells[c] = _paper_money(cell, ar)
            elif c in pct_cols:
                cells[c] = document_digits(str(cell), "ar").replace(".", "\u066b")
            elif isinstance(cell, str) and _ISO_STAMP.fullmatch(cell.strip()):
                cells[c] = document_datetime(datetime.fromisoformat(cell.strip().replace("T", " ")), "ar")
            elif isinstance(cell, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", cell.strip()):
                cells[c] = document_date(cell.strip(), "ar")
            elif isinstance(cell, str) and _CLOCK.search(cell):
                # a clock time is a formatted value like a date, so every time inside the cell prints in the paper's
                # digits - including a shift schedule that reads "يوم كامل (09:00 - 18:00)" - while the words, the
                # codes and anything that is not a time are left exactly as stored
                cells[c] = _CLOCK.sub(lambda m: document_digits(m.group(0), "ar"), cell)
            elif c not in text_cols and isinstance(cell, str) and _PAPER_FIGURE.fullmatch(cell.strip()):
                # hours, minutes and counts are figures too: ١٫٣٥ and ٠٨:٣٠, never a Latin 1.35 beside Arabic labels
                cells[c] = _paper_figure(cell.strip())
        out.append(cells)
    return out


def finish_sheet(sheet: Sheet, report_type: str, ar: bool) -> tuple[str, str, Sheet]:
    """Title, subtitle and the sheet with Arabic headers and the "no records" row applied."""
    headers, rows = sheet.headers, sheet.rows
    if not rows:
        rows = [[_AR_VALUES["No records found"] if ar else "No records found"] + [""] * (len(headers) - 1)]
    stamp = document_datetime(clock.now(), "ar" if ar else "en")
    period = period_text(sheet.period, ar)
    is_attendance = report_type == "attendance"
    if ar:
        headers = [_AR_HEADERS.get(h, h) for h in headers]
        title = f"فارما كور: {_AR_TITLES[report_type]}" + (f" {period}" if period and is_attendance else "")
        subtitle = f"تاريخ الإصدار: {stamp}"
        if period and not is_attendance:
            subtitle += f" | الفترة: {period}"
    else:
        title = f"PharmaCore Report — {report_type.replace('_', ' ').title()}"
        if period and is_attendance:
            title = f"PharmaCore Attendance — {period}"
        subtitle = f"Generated on {stamp}"
        if period and not is_attendance:
            subtitle += f" | Period: {period}"
    return title, subtitle, Sheet(headers, rows, sheet.money_cols, sheet.text_cols, sheet.period)


def excel_title(report_type: str, ar: bool) -> str:
    return _AR_TITLES[report_type] if ar else report_type
