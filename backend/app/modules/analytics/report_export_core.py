"""The parts of a report export that every builder shares: the request, the sheet, the Arabic tables.

Moved out of report_export.py without a change of behaviour. report_export imports these names back, so
anything that imported or patched them on that module still resolves.
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.models import User
from app.shared.services import D, money_float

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
