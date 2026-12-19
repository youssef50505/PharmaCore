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
from app.modules.analytics.reports_figures import margin_pct
from app.modules.inventory.transit_value import in_transit_lines
from app.shared.print_format import (
    document_date,
    document_datetime,
    document_digits,
    document_money,
    document_month,
)
from app.shared.services import D, money_float, tablets_per_box_expr

SALES_EXPORT_CAP = 5000


REPORT_MIN_YEAR, REPORT_MAX_YEAR = 2000, 2100  # same year bounds as ?month= (app.core.monthcheck)


def check_report_dates(*dates: Optional[date]) -> None:
    """A date typed into a report must be a year the reports can compute. 0001-01-01 and 9999-12-31 reached
    `end + 1 day` / `end - N days` arithmetic and answered 500 instead of a clear 400."""
    for d in dates:
        if d is not None and not REPORT_MIN_YEAR <= d.year <= REPORT_MAX_YEAR:
            raise ApiError(400, "date_range_invalid", f"Dates must be between {REPORT_MIN_YEAR} and {REPORT_MAX_YEAR}")


def report_period(days: int, date_from: Optional[date], date_to: Optional[date]) -> tuple[date, date]:
    """Inclusive date range for a report; defaults to the last `days` days ending today."""
    check_report_dates(date_from, date_to)
    end = date_to or clock.today()
    start = date_from or (end - timedelta(days=days - 1))
    if start > end:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if (end - start).days > 730:
        raise ApiError(400, "date_range_too_long", "Period too long (max 2 years)")
    return start, end


def day_bounds(start: date, end: date) -> tuple[datetime, datetime]:
    """Half-open datetime window [start 00:00, end + 1 day 00:00) covering both dates."""
    return datetime.combine(start, datetime.min.time()), datetime.combine(end + timedelta(days=1), datetime.min.time())


_AR_HEADERS = {
    "Type": "النوع", "Severity": "الأهمية", "Title": "العنوان", "Message": "الرسالة", "Read": "مقروء",
    "Invoice": "الفاتورة", "Date": "التاريخ", "Cashier": "الكاشير", "Payment": "الدفع",
    "Total (EGP)": "الإجمالي (ج.م)", "Profit (EGP)": "الربح (ج.م)", "Profit before returns (EGP)": "الربح قبل المرتجعات (ج.م)",
    "Profit in period (EGP)": "الربح في الفترة (ج.م)", "Invoice net of returns (EGP)": "صافي الفاتورة بعد المرتجعات (ج.م)", "Status": "الحالة",
    "Net of returns (EGP)": "صافي بعد المرتجعات (ج.م)",
    "Customer": "العميل", "Phone": "التليفون", "Invoices": "الفواتير", "Debt (EGP)": "المديونية (ج.م)", "Last Purchase": "آخر شراء",
    "Unit": "الوحدة", "Units Sold": "الوحدات المباعة", "Revenue (EGP)": "الإيراد (ج.م)",
    "Medicine": "الدواء", "Branch": "الفرع", "Batch": "التشغيلة", "Expiry": "الصلاحية",
    "Qty": "الكمية", "Loose Tablets": "أقراص سائبة", "Cost (EGP)": "التكلفة (ج.م)", "Total Cost (EGP)": "إجمالي التكلفة (ج.م)",
    "Barcode": "الباركود", "Category": "التصنيف", "Available Qty": "الكمية المتاحة",
    "Min Stock": "حد الطلب", "Purchase Price": "سعر الشراء (ج.م)",
    "Expiry Date": "تاريخ الصلاحية", "Days Left": "الأيام المتبقية", "Cost Value (EGP)": "قيمة التكلفة (ج.م)",
    "Description": "الوصف", "Method": "الطريقة", "Amount (EGP)": "المبلغ (ج.م)",
    "PO Number": "رقم الأمر", "Order Date": "تاريخ الأمر", "Supplier": "المورد",
    "Orders": "أوامر الشراء", "Purchased (EGP)": "المشتريات (ج.م)",
    "Paid (EGP)": "المدفوع (ج.م)", "Remaining (EGP)": "المتبقي (ج.م)",
    "Employee": "الموظف", "Schedule": "الجدول", "Day Off": "الإجازة الأسبوعية", "Days": "الأيام", "Hours": "الساعات",
    "Late (min)": "التأخير (د)", "Early Leave (min)": "انصراف مبكر (د)", "Overtime (min)": "إضافي (د)",
    "Leave (days)": "إجازات (أيام)", "Absent (days)": "غياب (أيام)", "Missing Checkout": "بدون انصراف",
    "Session Hours": "ساعات الجلسات", "Manual Hours": "ساعات الحضور اليدوي", "Forgotten Logouts": "خروج منسي",
    "Rota Scheduled (h)": "مجدول (ساعة)", "Rota Diff (h)": "الفرق (ساعة)", "Rota Late (days)": "أيام التأخير", "Rota Absent (days)": "أيام الغياب",
    "Invoices": "الفواتير", "Sales (EGP)": "المبيعات (ج.م)", "Margin %": "هامش الربح %",
    "Payment Terms": "شروط الدفع", "Not due (EGP)": "غير مستحق (ج.م)", "1-30 days (EGP)": "1-30 يوم (ج.م)",
    "31-60 days (EGP)": "31-60 يوم (ج.م)", "61-90 days (EGP)": "61-90 يوم (ج.م)", "90+ days (EGP)": "أكثر من 90 يوم (ج.م)",
    "Total Due (EGP)": "إجمالي المستحق (ج.م)",
    "Contact": "المسؤول", "Phone": "الهاتف", "Balance Due (EGP)": "المستحق (ج.م)",
}
_AR_TITLES = {
    "sales": "تقرير المبيعات والأرباح", "inventory": "تقييم المخزون", "low_stock": "تقرير النواقص",
    "expired": "المنتهي وقريب الصلاحية", "financial": "التقرير المالي والمصروفات",
    "suppliers": "تقرير الموردين", "purchases": "تقرير أوامر الشراء", "purchases_by_supplier": "تقرير المشتريات لكل مورد", "attendance": "تقرير الحضور للرواتب", "daily_profit": "المبيعات والربح يوم بيوم", "sales_by_medicine": "تقرير المبيعات لكل صنف", "sales_by_customer": "تقرير المبيعات لكل عميل", "expiry_action": "تقرير الصلاحية لكل دفعة", "payables_aging": "أعمار مستحقات الموردين", "notifications": "سجل التنبيهات",
}
_AR_NOTIF_CATEGORY = {"low_stock": "نواقص", "expiry": "الصلاحية", "payables_overdue": "مستحقات الموردين", "shift_difference": "درج الشيفت", "security": "الأمان", "system": "النظام", "backup": "النسخ الاحتياطي", "purchase": "المشتريات"}
_AR_SEVERITY = {"info": "معلومة", "warning": "تحذير", "critical": "حرج"}
_AR_VALUES = {
    "cash": "نقدي", "bank": "بنك", "card": "بطاقة", "instapay": "إنستاباي", "credit": "آجل", "wallet": "محفظة", "insurance": "تأمين", "bank_transfer": "تحويل بنكي",
    "completed": "مكتملة", "refunded": "مرتجعة", "pending": "قيد الانتظار", "partial": "جزئي",
    "received": "تم الاستلام", "cancelled": "ملغاة", "No records found": "لا توجد بيانات",
    # the selling unit a per-medicine row is counted in (the sheet's Unit column): an Arabic sheet says it in Arabic
    "box": "علبة", "strip": "شريط", "tablet": "قرص",
    # a stock write-off is not a payment: nothing left a drawer or a bank. In an Arabic sheet the method column said
    # "internal" in English on the one line that explains a stock loss (issue #1479).
    "internal": "بدون حركة نقدية",
}

# Free-text-ish values that the system itself writes in English; translated in the Arabic exports, anything else passes through.
AR_EXPENSE_CATEGORY = {"salaries": "المرتبات", "rent": "الإيجار", "utilities": "المرافق", "marketing": "التسويق", "maintenance": "الصيانة", "other": "أخرى",
                       "purchase": "المشتريات", "backup": "النسخ الاحتياطي",
                       # every damaged-stock write-off and expired-batch disposal carries this category
                       "damage_loss": "تلف مخزون",
                       # a manual adjustment or a stocktake: the loss the ledger books to 6900
                       "stock_loss": "تسويات المخزون",
                       # a drawer counted short or over at shift close: the ledger books the difference to 6600
                       "drawer_variance": "فرق الخزنة",
                       # a debt the owner gave up collecting: the ledger books the loss to 6110 (#1484)
                       "bad_debt": "ديون معدومة"}
# English labels for a category whose key is not already a word: every other row of a printed sheet reads as words, so
# a raw key like "drawer_variance" on the owner's sheet reads as a bug (#1577 owns the one shared table).
EN_EXPENSE_CATEGORY = {"stock_loss": "Stock loss", "drawer_variance": "Drawer difference", "bad_debt": "Bad debt written off"}
# The fixed medicine category list of the medicines page (frontend MedicinesPage CATEGORIES); other values pass through.
AR_MEDICINE_CATEGORY = {"Analgesics": "مسكنات", "Antibiotics": "مضادات حيوية", "Cardiovascular": "القلب والأوعية", "Diabetes": "السكري",
                        "Gastrointestinal": "الجهاز الهضمي", "Respiratory": "الجهاز التنفسي", "Anticoagulants": "مضادات التجلط",
                        "Cold & Flu": "البرد والإنفلونزا", "Vitamins": "فيتامينات", "Topical": "موضعي", "Allergy": "حساسية",
                        "First Aid": "إسعافات أولية", "General": "عام"}
_AR_DAYS = {"monday": "الاثنين", "tuesday": "الثلاثاء", "wednesday": "الأربعاء", "thursday": "الخميس", "friday": "الجمعة", "saturday": "السبت", "sunday": "الأحد"}
_AR_SHIFT_NAMES = {"full day": "يوم كامل", "morning": "صباحي", "evening": "مسائي", "night": "ليلي", "afternoon": "ظهر"}


def ar_weekdays(text: str) -> str:
    """'Friday,Saturday' -> 'الجمعة، السبت'. Unknown words stay as typed."""
    parts = [p.strip() for p in (text or "").split(",") if p.strip()]
    return "، ".join(_AR_DAYS.get(p.lower(), p) for p in parts)


def ar_payment_terms(terms: str) -> str:
    """'Net 30' -> 'صافي 30 يوم', 'Cash on Delivery' -> 'عند الاستلام'. Other text is the pharmacy's own wording and stays."""
    t = (terms or "").strip()
    m = re.fullmatch(r"net\s*(\d+)(\s*days?)?", t, re.IGNORECASE)
    if m:
        return f"صافي {m.group(1)} يوم"
    if t.lower() in ("cash on delivery", "cod", "cash"):
        return "عند الاستلام"
    return terms or ""


def ar_shift_schedule(text: str) -> str:
    """'Morning (09:00 - 17:00)' -> 'صباحي (09:00 - 17:00)'. The time range is untouched."""
    m = re.match(r"^\s*([A-Za-z ]+?)\s*(\(.*\))?\s*$", text or "")
    if m and m.group(1).strip().lower() in _AR_SHIFT_NAMES:
        return _AR_SHIFT_NAMES[m.group(1).strip().lower()] + (f" {m.group(2)}" if m.group(2) else "")
    return text or ""


@dataclass
class Sheet:
    headers: list[str]
    rows: list[list]
    money_cols: list[int] = field(default_factory=list)
    text_cols: list[int] = field(default_factory=list)
    period: str = ""  # shown in the subtitle (the title for the attendance sheet)


@dataclass
class ExportRequest:
    db: Session
    user: User
    ar: bool
    branch_id: Optional[int]
    month: Optional[str]
    date_from: Optional[date]
    date_to: Optional[date]
    today: date = field(default_factory=clock.today)

    def name(self, obj, en_attr="name_en", ar_attr="name_ar") -> str:
        if obj is None:
            return ""
        if self.ar:
            return getattr(obj, ar_attr, "") or getattr(obj, en_attr, "") or ""
        return getattr(obj, en_attr, "") or ""

    def value(self, x) -> str:
        return _AR_VALUES.get(x, x) if self.ar else x

    def expense_category(self, cat: str) -> str:
        return AR_EXPENSE_CATEGORY.get(cat, cat) if self.ar else EN_EXPENSE_CATEGORY.get(cat, cat)

    def medicine_category(self, cat: str) -> str:
        return AR_MEDICINE_CATEGORY.get(cat, cat) if self.ar else cat

    def pick(self, en: str, ar: str) -> str:
        return ar if self.ar else en

    def total_label(self) -> str:
        return self.pick("TOTAL", "الإجمالي")

    def range_title(self, start: date, end: date) -> str:
        return f"{start.isoformat()} {self.pick('to', 'إلى')} {end.isoformat()}"

    def limited_note(self, n: int, unit_en: str, unit_ar: str) -> str:
        return self.pick(f"Showing the latest {SALES_EXPORT_CAP} of {n} {unit_en}; the total covers all of them",
                         f"معروض آخر {SALES_EXPORT_CAP} من {n} {unit_ar}، والإجمالي يشمل الكل")

    def cut_note(self, shown: int, n: int, unit_en: str, unit_ar: str) -> str:
        """A list cut at `shown` rows says so (an export must never drop rows silently)."""
        return self.pick(f"Showing the latest {shown} of {n} {unit_en}", f"معروض آخر {shown} من {n} {unit_ar}")


NOTIFICATIONS_EXPORT_CAP = 1000


def _open_range(date_from: Optional[date], date_to: Optional[date]) -> tuple[date, date]:
    """Range where either end may be missing (no start = since ever, no end = today); no length cap."""
    check_report_dates(date_from, date_to)
    start, end = date_from or date.min, date_to or clock.today()
    if start > end:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    return start, end


def _money(x) -> str:
    return f"{money_float(D(x)):.2f}"


def _sum(values) -> Decimal:
    return sum(values, Decimal("0"))


def pct_of(part: Decimal, whole: Decimal) -> Decimal:
    """part as a percent of whole, one decimal, rounded half up like money (the default quantize rounds half to even,
    so 12.25 % showed as 12.2 while 12.35 % showed as 12.4). 0.0 when whole is zero."""
    return (D(part) / D(whole) * D(100)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP) if whole else Decimal("0.0")


_pct = pct_of
_margin = margin_pct


def _rota_cells(e: dict) -> list[str]:
    """Rota columns of the attendance export (owner only); "-" for an employee with no rota slots."""
    if e.get("rota_scheduled_hours") is None:
        return ["-", "-", "-", "-"]
    return [f"{e['rota_scheduled_hours']:.2f}", f"{e['rota_difference']:+.2f}", str(e["rota_late_count"]), str(e["rota_absent_count"])]


_ATTENDANCE_HEADERS = ("Employee", "Schedule", "Day Off", "Days", "Hours", "Late (min)", "Early Leave (min)",
                       "Overtime (min)", "Leave (days)", "Absent (days)", "Missing Checkout", "Session Hours",
                       "Manual Hours", "Forgotten Logouts")
_ROTA_HEADERS = ("Rota Scheduled (h)", "Rota Diff (h)", "Rota Late (days)", "Rota Absent (days)")


def _attendance_headers(with_rota: bool) -> list[str]:
    """The export's columns: the figures every reader sees, plus the rota columns that are owner only."""
    return list(_ATTENDANCE_HEADERS) + (list(_ROTA_HEADERS) if with_rota else [])


def _attendance_row(e: dict, req: ExportRequest, with_rota: bool) -> list:
    """One employee as a row: name and schedule in the export's language, every figure as text, "-" where a figure
    does not apply to him."""
    row = [
        (e["name_ar"] or e["name_en"]) if req.ar else e["name_en"],
        (ar_shift_schedule(e["schedule"]) if req.ar else e["schedule"]) if e["schedule_known"] else req.pick("not set", "غير محدد"),
        ar_weekdays(e["weekly_off"]) if req.ar else e["weekly_off"],
        str(e["days_worked"]),
        f"{e['hours']:.2f}",
        str(e["late_minutes"]),
        str(e["early_leave_minutes"]),
        str(e["overtime_minutes"]),
        str(e["leave_count"]),
        str(e["absent_count"]) if e["schedule_known"] else "-",
        ",".join(e["unclosed_days"]) if e["unclosed_days"] else "-",
        f"{e['session_hours']:.2f}",
        f"{e['manual_hours']:.2f}",
        str(e["needs_review_count"]),
    ]
    return row + (_rota_cells(e) if with_rota else [])


def _attendance_totals(emps: list, req: ExportRequest, with_rota: bool) -> list:
    """The closing row: every figure summed over the employees, labelled in the export's language. The day off and
    the missing-checkout list have no total, so they stay empty."""
    row = [
        req.total_label(), "", "",
        str(sum(e["days_worked"] for e in emps)),
        f"{sum(e['hours'] for e in emps):.2f}",
        str(sum(e["late_minutes"] for e in emps)),
        str(sum(e["early_leave_minutes"] for e in emps)),
        str(sum(e["overtime_minutes"] for e in emps)),
        str(sum(e["leave_count"] for e in emps)),
        str(sum(e["absent_count"] for e in emps)),
        "",
        f"{sum(e['session_hours'] for e in emps):.2f}",
        f"{sum(e['manual_hours'] for e in emps):.2f}",
        str(sum(e["needs_review_count"] for e in emps)),
    ]
    if with_rota:
        row += [f"{sum(e['rota_scheduled_hours'] or 0 for e in emps):.2f}",
                f"{sum(e['rota_difference'] or 0 for e in emps):+.2f}",
                str(sum(e['rota_late_count'] or 0 for e in emps)),
                str(sum(e['rota_absent_count'] or 0 for e in emps))]
    return row


def _attendance_sheet(req: ExportRequest) -> Sheet:
    from app.modules.hr.attendance_report_service import build_report
    rep = build_report(req.db, req.user, req.month, req.branch_id, grace=10)
    emps = rep["employees"]
    with_rota = bool(emps) and "rota_difference" in emps[0]  # owner only
    rows = [_attendance_row(e, req, with_rota) for e in emps]
    if emps:
        rows.append(_attendance_totals(emps, req, with_rota))
    return Sheet(_attendance_headers(with_rota), rows, text_cols=[1, 2, 10], period=rep["month"])


def _notifications_sheet(req: ExportRequest) -> Sheet:
    start, end = report_period(30, req.date_from, req.date_to)
    lo, hi = day_bounds(start, end)
    query = (
        visible_notifications(req.db, req.user, req.branch_id)
        .filter(Notification.created_at >= lo, Notification.created_at < hi)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
    )
    rows = [
        [
            n.created_at.strftime("%Y-%m-%d %H:%M"),
            _AR_NOTIF_CATEGORY.get(n.category, n.category) if req.ar else n.category,
            _AR_SEVERITY.get(n.severity, n.severity) if req.ar else n.severity,
            (n.title_ar or n.title_en) if req.ar else n.title_en,
            (n.message_ar or n.message_en) if req.ar else n.message_en,
            req.pick("Yes" if n.is_read else "No", "نعم" if n.is_read else "لا"),
        ]
        for n in query.limit(NOTIFICATIONS_EXPORT_CAP).all()
    ]
    total = query.order_by(None).count()
    if total > NOTIFICATIONS_EXPORT_CAP:
        rows.append([req.cut_note(NOTIFICATIONS_EXPORT_CAP, total, "notifications", "إشعار")] + [""] * 5)
    return Sheet(["Date", "Type", "Severity", "Title", "Message", "Read"], rows, text_cols=[0, 1, 2, 3, 4, 5],
                 period=req.range_title(start, end))


def _daily_profit_sheet(req: ExportRequest) -> Sheet:
    start, end = report_period(30, req.date_from, req.date_to)
    lo, hi = day_bounds(start, end)
    # Same ledger rows as the analytics daily series and the finance page (accounting.sale_effects): a refund
    # counts negative on the day it was made and takes its tax and cost back; the sale keeps its sale day.
    per_day: dict[date, dict] = {
        start + timedelta(days=i): {"sales": Decimal("0"), "revenue": Decimal("0"), "profit": Decimal("0"), "n": 0}
        for i in range((end - start).days + 1)
    }
    by_day: dict[date, list] = {}
    for r in sale_effects(req.db, lo, hi, req.branch_id or None, by_day=True):
        by_day.setdefault(r["day"], []).append(r)
    for d, day_rows in by_day.items():
        t = acct_totals(day_rows)
        if d in per_day:
            per_day[d]["sales"] = t["sales_total"] - t["refund_total"]
            per_day[d]["revenue"] = t["revenue"]   # the margin's base, net of VAT, like every other screen (#2196)
            per_day[d]["profit"] = t["revenue"] - t["cogs"]
            per_day[d]["n"] = t["invoices"] - sum(r["count"] for r in day_rows if r["sign"] < 0 and r.get("whole"))
    rows = [[d.isoformat(), str(v["n"]), _money(v["sales"]), _money(v["profit"]), f"{_margin(v['profit'], v['revenue'])}"]
            for d, v in per_day.items()]
    tot_s = _sum(v["sales"] for v in per_day.values())
    tot_p = _sum(v["profit"] for v in per_day.values())
    tot_r = _sum(v["revenue"] for v in per_day.values())
    rows.append([req.total_label(), str(sum(v["n"] for v in per_day.values())), _money(tot_s), _money(tot_p),
                 f"{_margin(tot_p, tot_r)}"])
    return Sheet(["Date", "Invoices", "Sales (EGP)", "Profit (EGP)", "Margin %"], rows, money_cols=[2, 3], text_cols=[0],
                 period=req.range_title(start, end))


def _payables_aging_sheet(req: ExportRequest) -> Sheet:
    from app.modules.purchasing.purchases_service import compute_payables_aging as _payables_aging
    aging = _payables_aging(req.db)
    buckets = ("current", "1-30", "31-60", "61-90", "90+")
    rows = [
        [(a["name_ar"] or a["name_en"]) if req.ar else a["name_en"], (ar_payment_terms(a["payment_terms"]) if req.ar else a["payment_terms"])]
        + [f"{a['buckets'][k]:.2f}" for k in buckets] + [f"{a['balance_due']:.2f}"]
        for a in aging
    ]
    if aging:
        rows.append([req.total_label(), ""] + [_money(_sum(D(a["buckets"][k]) for a in aging)) for k in buckets]
                    + [_money(_sum(D(a["balance_due"]) for a in aging))])
    headers = ["Supplier", "Payment Terms", "Not due (EGP)", "1-30 days (EGP)", "31-60 days (EGP)", "61-90 days (EGP)", "90+ days (EGP)", "Total Due (EGP)"]
    return Sheet(headers, rows, money_cols=[2, 3, 4, 5, 6, 7], text_cols=[1])


def _sales_sheet(req: ExportRequest) -> Sheet:
    # #1200: the ledger counts a sale on the day it was made whether or not it was refunded later
    # (accounting.sale_effects), so the export lists refunded invoices too. Status says so and
    # Net of returns lands them at 0.00 on their own day.
    query, period, lo, hi = _sales_query(req)
    headers = ["Invoice", "Date", "Cashier", "Payment", "Total (EGP)", "Profit before returns (EGP)",
               "Profit in period (EGP)", "Invoice net of returns (EGP)", "Status"]
    shown = query.limit(SALES_EXPORT_CAP).all()
    ret_prof = returned_profit_by_sale(req.db, [s.id for s in shown])
    win = return_profit_effects(req.db, lo, hi, req.branch_id)
    rows = _sales_rows(req, shown, ret_prof, win)
    _append_totals_rows(req, query, shown, ret_prof, win, rows)
    if not can_see_profit(req.user):
        # a pharmacist sells without seeing what the shop makes: both profit columns leave, nothing else moves
        return _without_profit(headers, rows, period)
    return Sheet(headers, rows, money_cols=[4, 5, 6, 7], text_cols=[0, 1], period=period)


def _sales_query(req: ExportRequest):
    """The sales the sheet lists, the period title, and the window bounds (None when the file is unbounded)."""
    query = req.db.query(Sale).options(joinedload(Sale.cashier)).filter(
        Sale.status.in_(("completed", "refunded"))).order_by(Sale.created_at.desc())
    if req.branch_id:
        query = query.filter(Sale.branch_id == req.branch_id)
    period = ""
    lo = hi = None
    if req.date_from or req.date_to:
        start, end = report_period(30, req.date_from, req.date_to) if (req.date_from and req.date_to) else _open_range(req.date_from, req.date_to)
        lo, hi = day_bounds(start, end)
        query = query.filter(Sale.created_at >= lo, Sale.created_at < hi)
        period = req.range_title(start, end)
    return query, period, lo, hi


def _sales_rows(req: ExportRequest, shown: list, ret_prof: dict, win: dict) -> list[list]:
    """One row per listed invoice, with both profit columns.

    #1202: "Profit in period" is the ledger's own basis: the invoice's profit less the returns RECORDED IN THIS
    WINDOW, so the total equals the P&L for the same days even when a return lands on a later day than its sale.
    "Invoice net of returns" stays invoice-centric: the invoice minus every return recorded against it, whenever
    that happened. "Profit before returns" is the figure it was written at.
    """
    def in_window_effect(sale_id) -> Decimal:
        r = win.get(sale_id)
        return (r["amount"] - r["tax"] - r["cost"]) if r else Decimal("0")

    def profit(sale: Sale, net: bool) -> Decimal:
        gross = D(sale.total_amount) - D(sale.tax_amount) - D(sale.total_cost)
        return gross - in_window_effect(sale.id) if net else gross

    return [
        [
            s.invoice_number,
            s.created_at.strftime("%Y-%m-%d %H:%M"),
            req.name(s.cashier, "full_name_en", "full_name_ar"),
            req.value(s.payment_method),
            f"{s.total_amount:.2f}",
            _money(profit(s, False)),
            _money(profit(s, True)),
            _money(D(s.total_amount) - D(str(ret_prof.get(s.id, {}).get("amount", 0)))),
            req.value(s.status),
        ]
        for s in shown
    ]


def _append_totals_rows(req: ExportRequest, query, shown: list, ret_prof: dict, win: dict, rows: list) -> None:
    """The extra rows under the list: returns of earlier invoices, the total, and the cut note.

    Totals cover every matching sale, not only the rows listed, so they equal the on-screen figures.
    """
    count, amount, tax, cost = query.order_by(None).with_entities(
        func.count(Sale.id), func.coalesce(func.sum(Sale.total_amount), 0.0),
        func.coalesce(func.sum(Sale.tax_amount), 0.0), func.coalesce(func.sum(Sale.total_cost), 0.0)).one()
    if not (count or win):
        return
    if count > len(shown):  # the returns of the invoices the sheet could not list still belong in the totals
        ret_prof = returned_profit_by_sale(req.db, [i for (i,) in query.order_by(None).with_entities(Sale.id).all()])
    returned = _sum(r["amount"] for r in ret_prof.values())
    gross_profit = D(amount) - D(tax) - D(cost)
    effect = _sum((v["amount"] - v["tax"] - v["cost"]) for v in win.values())
    # a return booked in this window whose invoice was sold before it: the ledger takes its profit back here,
    # so the sheet needs the same line or its total would claim a tie it does not have (a day that only holds
    # returns of earlier invoices is not an empty day in the books)
    listed_ids = {s.id for s in shown}
    earlier_effect = _sum((v["amount"] - v["tax"] - v["cost"]) for sid, v in win.items() if sid not in listed_ids)
    # it sits above the total, as one of the things the total is made of, and says so: read after the
    # total it looked like a second subtraction of a figure the total already contained
    if earlier_effect:
        rows.append([req.pick("Returns on invoices outside this period (included in the total)",
                              "مرتجعات فواتير خارج الفترة (محسوبة في الإجمالي)"),
                     "", "", "", "", "", _money(-earlier_effect), "", ""])
    rows.append([req.total_label(), f"{count} " + req.pick("invoices", "فاتورة") if count else "", "", "",
                 _money(amount), _money(gross_profit), _money(gross_profit - effect),
                 _money(D(amount) - returned), ""])
    if count > SALES_EXPORT_CAP:
        rows.append([req.limited_note(count, "invoices", "فاتورة")] + [""] * 8)


def _without_profit(headers: list[str], rows: list[list], period: str) -> Sheet:
    """The same sheet with both profit columns dropped, for a user who may not see the shop's profit."""
    keep = [i for i, h in enumerate(headers) if not h.startswith("Profit")]
    money = [n for n, i in enumerate(keep) if headers[i] in ("Total (EGP)", "Invoice net of returns (EGP)")]
    return Sheet([headers[i] for i in keep], [[r[i] for i in keep] for r in rows],
                 money_cols=money, text_cols=[0, 1], period=period)


def _sales_by_medicine_sheet(req: ExportRequest) -> Sheet:
    """The whole per-medicine sales table for the period, net of refunds, with a totals row that equals the
    analytics summary and the day sheets for the same dates."""
    from app.modules.analytics.reports_service import _Scope, medicine_rows
    start, end = _open_range(req.date_from, req.date_to)
    lo = datetime.combine(start, datetime.min.time())
    hi = datetime.combine(end + timedelta(days=1), datetime.min.time())
    rows = medicine_rows(req.db, _Scope(req.branch_id, lo, hi))
    rows.sort(key=lambda r: (-D(r["revenue"]), r["medicine_id"]))
    show_profit = can_see_profit(req.user)
    headers = ["Medicine", "Unit", "Units Sold", "Revenue (EGP)"]
    if show_profit:
        headers.append("Profit (EGP)")
    body = []
    for r in rows:
        name = (r["name_ar"] or r["name_en"]) if req.ar else (r["name_en"] or r["name_ar"])
        line = [name, req.value(r["unit"]), str(r["units_sold"]), _money(r["revenue"])]
        if show_profit:
            line.append(_money(r["profit"]))
        body.append(line)
    # Units are counted per medicine in its own smallest unit, so a total across a mixed period would add boxes to
    # tablets. The TOTAL row says nothing there and the breakdown follows underneath, one row per unit.
    by_unit: dict = {}
    for r in rows:
        by_unit[r["unit"]] = by_unit.get(r["unit"], 0) + r["units_sold"]
    mixed = len(by_unit) > 1
    total_units = sum(r["units_sold"] for r in rows)
    total_revenue = sum((D(r["revenue"]) for r in rows), Decimal("0"))
    total = [req.total_label(), "", "-" if mixed else str(total_units), _money(total_revenue)]
    if show_profit:
        total.append(_money(sum((D(r["profit"]) for r in rows), Decimal("0"))))
    body.append(total)
    if mixed:
        for unit, qty in sorted(by_unit.items()):
            line = ["", req.value(unit), str(qty), ""]
            if show_profit:
                line.append("")
            body.append(line)
    sheet = Sheet(headers, body, money_cols=[3] + ([4] if show_profit else []), text_cols=[0, 1], period=req.range_title(start, end))
    return sheet
def _sales_by_customer_sheet(req: ExportRequest) -> Sheet:
    """Every customer who bought in the period, with the totals that tie to the ledger for the same window."""
    from app.modules.analytics.reports_service import sales_by_customer_report
    # the report owns the default window (last 90 days) and the date checks, so the sheet asks it rather than
    # opening the range here: _open_range would default to year 1 and the export guard refuses that
    data = sales_by_customer_report(req.branch_id, req.date_from, req.date_to, req.db, req.user)
    start, end = date.fromisoformat(data["period"]["from"]), date.fromisoformat(data["period"]["to"])
    headers = ["Customer", "Phone", "Invoices", "Revenue (EGP)", "Debt (EGP)", "Last Purchase"]
    body = []
    for r in data["rows"]:
        name = (r["name_ar"] or r["name_en"]) if req.ar else (r["name_en"] or r["name_ar"])
        body.append([name, r["phone"] or "", str(r["invoices"]), _money(r["revenue"]), _money(r["debt_balance"]),
                     (r["last_purchase"] or "")[:10]])
    t = data["totals"]
    body.append([req.total_label(), "", str(t["invoices"]), _money(t["revenue"]),
                 _money(sum((D(r["debt_balance"]) for r in data["rows"]), Decimal("0"))), ""])
    return Sheet(headers, body, money_cols=[3, 4], text_cols=[0, 1, 5], period=req.range_title(start, end))


def _inventory_sheet(req: ExportRequest) -> Sheet:
    query = req.db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch))
    if req.branch_id:
        query = query.filter(MedicineBatch.branch_id == req.branch_id)
    headers = ["Medicine", "Branch", "Batch", "Expiry", "Qty", "Loose Tablets", "Cost (EGP)", "Total Cost (EGP)"]

    def row(b: MedicineBatch) -> list:
        # an opened box leaves loose tablets with quantity 0: they are still stock on hand and still worth
        # money (same rule as valuation_summary and the expiry reports), priced pro-rata as a share of a box
        loose = b.loose_units or 0
        tpb = max(1, b.medicine.strips_per_box or 1) * max(1, b.medicine.tablets_per_strip or 1) if b.medicine else 1
        return [
            req.name(b.medicine), req.name(b.branch), b.batch_number, b.expiry_date.isoformat(), str(b.quantity),
            str(loose), f"{b.purchase_price:.2f}", _money((D(b.quantity) + D(loose) / D(tpb)) * D(b.purchase_price)),
        ]

    rows = [row(b) for b in query.all() if b.quantity > 0 or (b.loose_units or 0) > 0]
    # Stock on a transfer that is still on the road is in no batch row, so the report read low by its value while
    # 1200 carried it (#2516). Each line gets a row of its own, marked in the batch column, so the report's total
    # ties to the ledger mid-transfer instead of quietly losing the goods until someone at the other branch
    # confirms receipt.
    for item in in_transit_lines(req.db, req.branch_id):
        t, ln = item["transfer"], item["line"]
        rows.append([
            req.name(t.medicine),
            f"{req.name(t.from_branch)} → {req.name(t.to_branch)}",
            f"{ln.batch_number} ({req.pick('in transit', 'في الطريق')})",
            ln.expiry_date.isoformat() if ln.expiry_date else "",
            str(int(item["boxes"])),
            "", f"{D(ln.purchase_price or 0):.2f}", _money(item["cost_value"]),
        ])
    if not can_see_profit(req.user):
        return Sheet(headers[:6], [r[:6] for r in rows], text_cols=[2, 3])
    return Sheet(headers, rows, money_cols=[6, 7], text_cols=[2, 3])


def _low_stock_sheet(req: ExportRequest) -> Sheet:
    # Sellable quantity per medicine decided in SQL (same rule as serialize_medicine and the medicines list:
    # active, unexpired batches, whole tablets on both sides so the loose tablets of opened boxes count and
    # no float division can flip a boundary), so the export no longer loads every medicine and batch row.
    tpb = tablets_per_box_expr()  # the one pack-size expression, shared with the low-stock rule
    sellable = req.db.query(
        MedicineBatch.medicine_id.label("mid"),
        func.coalesce(func.sum(MedicineBatch.quantity * tpb + MedicineBatch.loose_units), 0).label("tablets"),
    ).join(
        Medicine, Medicine.id == MedicineBatch.medicine_id
    ).filter(
        MedicineBatch.status == "active",
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
        MedicineBatch.expiry_date > req.today,
    )
    if req.branch_id:
        sellable = sellable.filter(MedicineBatch.branch_id == req.branch_id)
    sellable = sellable.group_by(MedicineBatch.medicine_id).subquery()
    meds = (
        req.db.query(Medicine, func.coalesce(sellable.c.tablets, 0))
        .outerjoin(sellable, sellable.c.mid == Medicine.id)
        .filter(Medicine.is_active == True)  # noqa: E712
        .filter(func.coalesce(sellable.c.tablets, 0) <= Medicine.min_stock * tpb)
        .order_by(Medicine.name_en.asc(), Medicine.id.asc())
        .all()
    )
    headers = ["Barcode", "Medicine", "Category", "Available Qty", "Min Stock", "Purchase Price"]
    rows = [
        # the SQL compares whole tablets; the column shows box-equivalents (whole boxes down) as before
        [m.barcode, req.name(m), req.medicine_category(m.category),
         str(int(tablets or 0) // (max(1, m.strips_per_box or 1) * max(1, m.tablets_per_strip or 1))),
         str(m.min_stock), f"{m.purchase_price:.2f}"]
        for m, tablets in meds
    ]
    if not can_see_profit(req.user):
        return Sheet(headers[:5], [r[:5] for r in rows], text_cols=[0])
    return Sheet(headers, rows, money_cols=[5], text_cols=[0])


def _near_days(db: Session) -> int:
    """The owner's near_expiry_days setting (default 60): the same window as the expiry-by-branch report, the alerts and the dashboard."""
    from app.modules.analytics.dashboard_service import _near_days as owner_setting
    return owner_setting(db)


def _expired_sheet(req: ExportRequest) -> Sheet:
    # loose tablets of an opened box are stock at risk too (same rule as the expiry-by-branch report):
    # a loose-only batch is listed with its loose count, and the cost value prices loose tablets pro-rata
    query = req.db.query(MedicineBatch).options(joinedload(MedicineBatch.medicine), joinedload(MedicineBatch.branch)).filter(
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0), MedicineBatch.expiry_date <= req.today + timedelta(days=_near_days(req.db))
    )
    if req.branch_id:
        query = query.filter(MedicineBatch.branch_id == req.branch_id)
    headers = ["Medicine", "Branch", "Batch", "Expiry Date", "Days Left", "Qty", "Cost Value (EGP)"]
    rows = []
    for b in query.order_by(MedicineBatch.expiry_date.asc()).all():
        tpb = D(max(1, b.medicine.strips_per_box or 1) * max(1, b.medicine.tablets_per_strip or 1))
        qty_label = f"{b.quantity} (+{b.loose_units} loose)" if b.loose_units else str(b.quantity)
        rows.append([
            req.name(b.medicine), req.name(b.branch), b.batch_number, b.expiry_date.isoformat(),
            str((b.expiry_date - req.today).days), qty_label, _money((D(b.quantity) + D(b.loose_units) / tpb) * D(b.purchase_price)),
        ])
    if not can_see_profit(req.user):
        return Sheet(headers[:6], [r[:6] for r in rows], text_cols=[2, 3])
    return Sheet(headers, rows, money_cols=[6], text_cols=[2, 3])


def _expiry_action_sheet(req: ExportRequest) -> Sheet:
    """The actionable expiry list: which batch, how much of it is still sellable, what it would still bring in,
    and whether it can go back to the supplier. Cost never appears here - a pharmacist reads this sheet."""
    from app.modules.analytics.reports_service import expiry_action_report
    report = expiry_action_report(req.db, req.user, branch_id=req.branch_id)
    bucket_en = {"expired": "Expired", "within_30": "Expires within 30 days", "within_window": "Expires in the alert window"}
    bucket_ar = {"expired": "منتهي", "within_30": "ينتهي خلال ٣٠ يوم", "within_window": "داخل فترة التنبيه"}
    headers = ["Medicine", "Batch", "Expiry Date", "Days Left", "Boxes", "Loose Tablets", "Sale Value (EGP)",
               "Supplier", "Purchase Order", "Action"]
    if req.ar:
        headers = ["الصنف", "الدفعة", "تاريخ الانتهاء", "الأيام المتبقية", "علب", "أقراص فضفاضة",
                   "قيمة البيع (ج.م)", "المورد", "أمر الشراء", "الحالة"]
    rows = []
    for r in report["rows"]:
        name = (r["name_ar"] or r["name_en"]) if req.ar else (r["name_en"] or r["name_ar"])
        supplier = r["supplier_name_ar"] if req.ar else r["supplier_name_en"]
        rows.append([
            name,
            r["batch_number"],
            r["expiry_date"],
            str(r["days_left"]),
            str(r["quantity"]),
            str(r["loose_units"]),
            f'{r["sale_value"]:.2f}',
            supplier or "",
            str(r["purchase_order_id"] or ""),
            (bucket_ar if req.ar else bucket_en)[r["bucket"]],
        ])
    rows.append(["الإجمالي" if req.ar else "TOTAL", "", "", "", "", "",
                 f'{report["totals"]["sale_value"]:.2f}', "", "", ""])
    return Sheet(headers, rows, money_cols=[6], text_cols=[1, 2])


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
            f"{D(p.total_amount) + D(p.tax_amount or 0):.2f}",
            f"{p.paid_amount:.2f}",
            _money(_po_remaining(p)),
        ]
        for p in query.limit(SALES_EXPORT_CAP).all()
    ]
    count, total, tax_total, paid = query.order_by(None).with_entities(
        func.count(PurchaseOrder.id), func.coalesce(func.sum(PurchaseOrder.total_amount), 0.0),
        func.coalesce(func.sum(func.coalesce(PurchaseOrder.tax_amount, 0)), 0.0),
        func.coalesce(func.sum(PurchaseOrder.paid_amount), 0.0)).one()
    if count:
        owing = query.order_by(None).filter(PurchaseOrder.status.in_(["received", "partial"])).all()
        remaining = _sum(_po_remaining(p) for p in owing)
        rows.append([req.total_label(), f"{count} " + req.pick("orders", "أمر"), "", "", "",
                     _money(D(total) + D(tax_total)), _money(paid), _money(remaining)])
        if count > SALES_EXPORT_CAP:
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
