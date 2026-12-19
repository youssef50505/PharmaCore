import re
"""Monthly payslip PDF (A4), one page per employee. Read only: it formats a row of the attendance report."""
import io

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.shared.services import D, _escape, _register_fonts, shape_ar
from app.shared.pdf import seller_identity_rows
from app.shared.print_format import document_digits, document_money, document_month

ROLE_AR = {"admin": "المدير", "pharmacist": "صيدلي", "assistant": "مساعد", "shift_manager": "مدير وردية", "inventory_manager": "مدير مخزون",
           "delivery": "مندوب توصيل", "cashier": "كاشير"}


def net_pay(e: dict) -> float:
    # statutory fields are absent in rows frozen before they existed: .get(..., 0) keeps those payslips unchanged
    return round(float(e.get("total_pay", 0)) + float(e.get("bonus_amount", 0)) - float(e.get("advance_deduction", 0))
                 - float(e.get("insurance_employee", 0)) - float(e.get("income_tax", 0)), 2)


def unpaid_note(e: dict, ar: bool) -> str:
    """A net of zero or less is never paid by the payroll run and is not carried into the next month. The payslip says so."""
    if net_pay(e) > 0:
        return ""
    return ("صافي المرتب أقل من أو يساوي صفر: لن يُصرف هذا الشهر ولا يُرحَّل للشهر التالي، ويحتاج تسوية يدوية من المالك."
            if ar else "Net pay is zero or below: it is not paid this month and is not carried into the next one. The owner settles it by hand.")


def _money(v: float, ar: bool) -> str:
    """The shared printed-money shape: Arabic-Indic digits and Arabic separators on Arabic paper."""
    return f"{document_money(v, 'ar' if ar else 'en')} " + ("ج.م" if ar else "EGP")


_CLOCK = re.compile(r"(?<![0-9])[0-9]{1,2}:[0-9]{2}(:[0-9]{2})?(?![0-9])")


def _num(value, ar: bool) -> str:
    """A count, an hours figure or a rate as paper prints it: ٥, ١٫٣٥, ٢٢٥٫٠٠."""
    text = f"{value:.2f}" if isinstance(value, float) else str(value)
    return document_digits(text, "ar").replace(".", "\u066b") if ar else text


def _paper_text(text, ar: bool):
    """Clock times inside a value print in the paper's digits (a schedule reads "يوم كامل (٠٩:٠٠ - ١٨:٠٠)"); the words
    and anything that is not a time are left as stored."""
    if not ar or not isinstance(text, str):
        return text
    return _CLOCK.sub(lambda m: document_digits(m.group(0), "ar"), text)


def payslip_blocks(e: dict, ar: bool, month: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """The text a payslip is made of, before it is drawn: one (heading, [(label, value), ...]) per block.

    The PDF writer draws exactly these strings, so a test can check the words and the figures without reading a PDF:
    a Latin digit or an ISO month in an Arabic payslip would have to appear here first."""
    info = [
        ("الموظف" if ar else "Employee", e["name_ar"] if ar and e.get("name_ar") else e["name_en"]),
        ("الوظيفة" if ar else "Role", ROLE_AR.get(e.get("role", ""), e.get("role", "")) if ar else e.get("role", "")),
        ("الجدول" if ar else "Schedule", _paper_text(e.get("schedule") or "-", ar)),
        ("أيام العمل" if ar else "Days worked", _num(e["days_worked"], ar)),
        ("أساس الأجر" if ar else "Pay basis", pay_basis(e, ar)),
        ("إجمالي الساعات" if ar else "Total hours", _num(e["hours"], ar)),
    ]
    reg_h = e["hours"] - e.get("overtime_paid_hours", 0)
    # A full month with no attendance rows is paid as the month, not as hours (attendance_report_service sets
    # full_salary_no_attendance). The hours line would read "0.00 hours" beside a full month's pay, and an
    # employee holding that slip is right to ask how 0 hours became 6,000 (issue 2197).
    if e.get("full_salary_no_attendance"):
        reg_label = "أجر الشهر (لا يوجد سجل حضور)" if ar else "Month pay (no attendance records)"
    else:
        reg_label = f"أجر الساعات العادية ({_num(reg_h, ar)} ساعة)" if ar else "Regular pay (%.2f h)" % reg_h
    earn = [
        ("المرتب الأساسي" if ar else "Base salary", _money(e["salary"], ar)),
        ("سعر الساعة" if ar else "Hourly rate", _money(e["hourly_rate"], ar)),
        (reg_label, _money(e["regular_pay"], ar)),
        ((f"أجر الإضافي ({_num(e.get('overtime_paid_hours', 0), ar)} ساعة × {_num(e.get('overtime_multiplier'), ar)})")
         if ar else "Overtime pay (%.2f h x %s)" % (e.get("overtime_paid_hours", 0), e.get("overtime_multiplier")),
         _money(e["overtime_pay"], ar)),
        (("مكافأة" + (f" ({e['bonus_note']})" if e.get("bonus_note") else "")) if ar
         else "Bonus" + (f" ({e['bonus_note']})" if e.get("bonus_note") else ""), _money(e.get("bonus_amount", 0), ar)),
        ("بدل" if ar else "Allowance", _money(e.get("allowance_amount", 0), ar)),
    ]
    ded = []
    if e.get("insurance_employee"):
        ded.append(("تأمينات اجتماعية (حصة الموظف)" if ar else "Social insurance (employee share)",
                    "- " + _money(e["insurance_employee"], ar)))
    if e.get("income_tax"):
        ded.append(("ضريبة الدخل" if ar else "Income tax", "- " + _money(e["income_tax"], ar)))
    for ln in e.get("advance_lines", []):
        if ln["status"] == "skipped":
            continue
        ded.append(((f"قسط سلفة {ln['period']}" + (f" - {ln['note']}" if ln.get("note") else "")) if ar
                    else f"Advance installment {ln['period']}" + (f" - {ln['note']}" if ln.get("note") else ""),
                    "- " + _money(ln["amount"], ar)))
    if not ded:
        ded.append(("خصومات" if ar else "Deductions", _money(0, ar)))
    flags = [
        ("تأخير" if ar else "Late",
         f"{_num(e['late_count'], ar)} مرة، {_num(e['late_minutes'], ar)} دقيقة" if ar
         else f"{e['late_count']} ({e['late_minutes']} min)"),
        ("خروج بدري" if ar else "Early leave",
         f"{_num(e['early_leave_count'], ar)} مرة، {_num(e['early_leave_minutes'], ar)} دقيقة" if ar
         else f"{e['early_leave_count']} ({e['early_leave_minutes']} min)"),
        ("غياب (أيام)" if ar else "Absent (days)", _num(e["absent_count"], ar)),
        ("قيمة الغياب (غير مستحقة)" if ar else "Absent pay (not earned)", _money(e.get("absence_pay", 0), ar)),
    ]
    return [("بيانات الموظف" if ar else "Employee", info), ("المستحقات" if ar else "Earnings", earn),
            ("الخصومات" if ar else "Deductions", ded), ("الحضور" if ar else "Attendance", flags)]


def build_payslips_pdf(employees: list[dict], month: str, settings: dict[str, str], lang: str = "ar",
                       identity_note: str = "") -> bytes:
    ar = lang == "ar"
    ok = _register_fonts()
    base, bold = ("PCSans", "PCSans-Bold") if ok else ("Helvetica", "Helvetica-Bold")
    t = (lambda s: shape_ar(s)) if ar else (lambda s: s)
    align = TA_RIGHT if ar else TA_LEFT
    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], fontName=bold, fontSize=17, alignment=TA_CENTER)
    sub = ParagraphStyle("s", parent=styles["Normal"], fontName=base, fontSize=10.5, alignment=TA_CENTER, textColor=colors.HexColor("#475569"))
    cell = ParagraphStyle("c", parent=styles["Normal"], fontName=base, fontSize=10.5, leading=15, alignment=align)
    cellb = ParagraphStyle("cb", parent=cell, fontName=bold)
    small = ParagraphStyle("sm", parent=cell, fontSize=8.5, textColor=colors.HexColor("#64748b"))

    def P(text, style=cell):
        return Paragraph(_escape(t(str(text))), style)

    def row(label, value, style=cell):
        pair = [P(label, cellb), P(_paper_text(value, ar), style)]
        return pair[::-1] if ar else pair  # RTL: label on the right

    name = settings.get("pharmacy_name_ar" if ar else "pharmacy_name_en", "PharmaCore")
    story = []
    for n, e in enumerate(employees):
        if n:
            story.append(PageBreak())
        story += [P(name, title), P(("قسيمة مرتب شهر " if ar else "Payslip for ") + document_month(month, lang), sub)]
        # Who issued the slip: the tax registration, the branch address and the phone the receipts
        # print (#2613). The name is the title already, so it is not repeated, and an empty setting is
        # left out rather than printed as a blank label.
        seller = [(label, value) for label, value in seller_identity_rows(settings, None, lang) if value]
        if seller:
            # One line, not four: a payslip is one page per employee and the block must not push a slip onto a second
            # page (test_payslip pins that), so the seller prints the way the receipt's shop line does.
            story.append(Spacer(1, 4))
            story.append(P(" · ".join(f"{label}: {value}" for label, value in seller), small))
        if identity_note:
            story.append(P(identity_note, ParagraphStyle("idn", parent=small, fontSize=8,
                                      textColor=colors.HexColor("#8a1c1c"))))
        story.append(Spacer(1, 10))
        def block(heading, rows_):
            tb = Table([[P(heading, cellb), ""]] + rows_, colWidths=[300, 215] if ar else [215, 300])
            tb.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6f4f1")), ("SPAN", (0, 0), (-1, 0)),
                                    ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                                    ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
            return tb
        for heading, pairs in payslip_blocks(e, ar, month):
            rows_ = [row(label, value) for label, value in pairs]
            story += [block(heading, rows_), Spacer(1, 10)]
        net = Table([[P("صافي المرتب" if ar else "NET PAY", ParagraphStyle("n", parent=cellb, fontSize=13)), P(_money(net_pay(e), ar), ParagraphStyle("n2", parent=cellb, fontSize=13))][::-1 if ar else 1]],
                    colWidths=[300, 215] if ar else [215, 300])
        net.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#0f766e")), ("TEXTCOLOR", (0, 0), (-1, -1), colors.white),
                                 ("TOPPADDING", (0, 0), (-1, -1), 9), ("BOTTOMPADDING", (0, 0), (-1, -1), 9)]))
        for c in net._cellvalues[0]:
            c.style = ParagraphStyle("nw", parent=c.style, textColor=colors.white)
        note = unpaid_note(e, ar)
        story += [net, Spacer(1, 6 if note else 42)]
        if note:
            story += [P(note, ParagraphStyle("un", parent=small, fontSize=9.5, textColor=colors.HexColor("#b91c1c"))), Spacer(1, 30)]
        sig = Table([[P("توقيع الموظف" if ar else "Employee signature", small), P("توقيع المالك" if ar else "Owner signature", small)][::-1 if ar else 1]],
                    colWidths=[257, 257])
        sig.setStyle(TableStyle([("LINEABOVE", (0, 0), (-1, 0), 0.6, colors.HexColor("#94a3b8")), ("TOPPADDING", (0, 0), (-1, -1), 4)]))
        story += [sig]
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=44, bottomMargin=36)
    doc.build(story or [P("-")])
    return buf.getvalue()


def pay_basis(e: dict, ar: bool = False) -> str:
    """How the month's pay was worked out: pro rata for a leaver's or a new hire's month, otherwise the hours."""
    if e.get("pro_rata"):
        days, total = e.get("pro_rata_days", 0), e.get("pro_rata_scheduled_days", 0)
        return (f"أجر نسبي {days} من {total} يوم" if ar else f"Pro rata {days} of {total} days")
    if e.get("full_salary_no_attendance"):
        # nothing was recorded, so the pay was not worked out from hours: saying "hours worked" beside 0.00 hours
        # is the slip contradicting itself (issue 2197)
        return "شهر كامل بدون سجل حضور" if ar else "Full month, no attendance records"
    return "بالساعات" if ar else "Hours worked"


def build_payslips_xlsx(employees: list[dict], month: str, lang: str = "ar") -> bytes:
    """One row per employee with every pay component as a number, plus a total row. Read only."""
    from app.shared.services import build_excel_report
    ar = lang == "ar"
    headers = (["الموظف", "الوظيفة", "أيام العمل", "الساعات", "المرتب الأساسي", "سعر الساعة", "أجر الساعات العادية", "ساعات إضافي", "أجر الإضافي",
                "المكافأة", "البدل", "خصم السلف", "التأمينات", "ضريبة الدخل", "صافي المرتب", "تأخير (مرات)", "خروج بدري (مرات)", "غياب (أيام)",
                "قيمة الغياب (غير مستحقة)", "أساس الأجر"] if ar else
               ["Employee", "Role", "Days", "Hours", "Base salary", "Hourly rate", "Regular pay", "Overtime hours", "Overtime pay",
                "Bonus", "Allowance", "Advance deduction", "Insurance", "Income tax", "Net pay", "Late (times)", "Early leave (times)", "Absent (days)",
                "Absent pay (not earned)", "Pay basis"])
    rows = []
    for e in employees:
        rows.append([
            (e.get("name_ar") or e["name_en"]) if ar else e["name_en"],
            ROLE_AR.get(e.get("role", ""), e.get("role", "")) if ar else e.get("role", ""),
            e["days_worked"], round(e["hours"], 2), e["salary"], e["hourly_rate"], e["regular_pay"], e.get("overtime_paid_hours", 0), e["overtime_pay"],
            e.get("bonus_amount", 0.0), e.get("allowance_amount", 0.0), e.get("advance_deduction", 0.0), e.get("insurance_employee", 0.0), e.get("income_tax", 0.0),
            net_pay(e), e["late_count"], e["early_leave_count"], e["absent_count"], e.get("absence_pay", 0.0), pay_basis(e, ar),
        ])
    if rows:
        # the columns are money, and a column can hold a Decimal for one employee and a default 0.0 for the next, so
        # the total is summed as Decimal rather than relying on whichever type the first row happened to carry
        tot = lambda i: round(sum((D(r[i]) for r in rows), D(0)), 2)  # noqa: E731
        rows.append(["الإجمالي" if ar else "TOTAL", "", tot(2), tot(3), tot(4), "", tot(6), tot(7), tot(8), tot(9), tot(10), tot(11), tot(12), tot(13), tot(14), tot(15), tot(16), tot(17), tot(18), ""])
    # the sheet name is data, not paper: a "/" in ١٢/٢٠٢٦ is invalid in an Excel sheet title, so the month stays ISO here
    title = (f"مرتبات {month}" if ar else f"Payroll {month}")
    return build_excel_report(title, headers, rows, lang=lang, money_cols=[4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 18], text_cols=[0, 1, 19])
