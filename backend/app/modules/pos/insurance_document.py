"""The insurance company statement as paper: the pharmacy's identity, the period it covers, the claims raised in it,
the settlements received in it, and the balance the company still owes.

The figures are not computed here: `insurance_service.statement()` works them out once, as of the period's end from
the rows that moved them - each claim, each return and each settlement carries its own date - and both the screen and
this document print that one calculation as opening + claims - returns - settlements = closing. Two calculations of
the same money drift apart on the first change that touches one of them.
"""
import calendar
import io
import re
from datetime import date, datetime, time
from decimal import Decimal
from typing import Optional

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.models import Branch, Customer, Sale, SaleClaim, User
from app.modules.pos import insurance_service
from app.shared.pdf import (RtlParagraph, _escape, _register_fonts, build_pdf_report, pharmacy_identity,
                            report_period_text, report_signature_text, shape_ar)
from app.shared.print_format import document_date, document_datetime, document_digits, document_money
from app.shared.services import D, get_settings_dict

ZERO = Decimal("0")

_LABELS = {
    "ar": {
        "title": "كشف حساب شركة تأمين",
        "company": "الشركة",
        "period": "الفترة",
        "from_word": "من",
        "to_word": "إلى",
        "from_start": "من البداية",
        "current_month": "الشهر الحالي",
        "printed": "طُبع في",
        "claims": "المطالبات المسجلة في الفترة",
        "claims_headers": ["الفاتورة", "التاريخ", "العميل", "العضو", "إجمالي الفاتورة", "التغطية",
                           "حصة الشركة", "مرتجع", "مسدد", "المستحق"],
        "claims_total": "إجمالي المطالبات",
        "settlements": "التسويات المستلمة في الفترة",
        "settle_headers": ["التاريخ", "المرجع", "الطريقة", "المبلغ", "توزيع المبلغ"],
        "settle_total": "إجمالي المستلم",
        "balance": "الرصيد",
        "opening": "رصيد سابق",
        "claimed": "مطالبات الفترة",
        "reversed": "مرتجعات (عكس مطالبات)",
        "settled": "تسويات الفترة",
        "closing": "الرصيد الختامي المستحق",
        "equation": "الرصيد الختامي = رصيد سابق + مطالبات الفترة − مرتجعات − تسويات الفترة",
        "signature": "توقيع المسؤول",
        "stamp": "الختم",
        "no_claims": "لا مطالبات مسجلة في الفترة.",
        "no_settlements": "لا تسويات مستلمة في الفترة.",
        "methods": {"bank": "تحويل بنكي", "cash": "كاش", "cheque": "شيك"},
    },
    "en": {
        "title": "Insurance company statement",
        "company": "Company",
        "period": "Period",
        "from_word": "from",
        "to_word": "to",
        "from_start": "from the start",
        "current_month": "current month",
        "printed": "Printed",
        "claims": "Claims raised in the period",
        "claims_headers": ["Invoice", "Date", "Customer", "Member", "Invoice total", "Coverage",
                           "Company share", "Returned", "Settled", "Outstanding"],
        "claims_total": "Total claims",
        "settlements": "Settlements received in the period",
        "settle_headers": ["Date", "Reference", "Method", "Amount", "Applied to"],
        "settle_total": "Total received",
        "balance": "Balance",
        "opening": "Opening balance",
        "claimed": "Claims in the period",
        "reversed": "Returns (claims reversed)",
        "settled": "Settlements in the period",
        "closing": "Closing balance the company owes",
        "equation": "Closing = opening + claims − returns − settlements",
        "signature": "Authorised signature",
        "stamp": "Stamp",
        "no_claims": "No claims were raised in the period.",
        "no_settlements": "No settlements were received in the period.",
        "methods": {"bank": "Bank transfer", "cash": "Cash", "cheque": "Cheque"},
    },
}


def _labels(lang: str) -> dict:
    return _LABELS["en" if str(lang).lower().startswith("en") else "ar"]


def _period(date_from: Optional[str], date_to: Optional[str]) -> tuple:
    """The period the document prints: the one the user chose, never an empty one.

    A statement with no dates is not a statement a company can file, and a paper that says "null" is worse than one
    that says which month it covers. With no dates at all the document covers the current month and says so; with one
    date it covers from that date to today, or from the beginning of the record to it."""
    df, dt = insurance_service._date(date_from, "from"), insurance_service._date(date_to, "to")
    if df and dt and df > dt:
        raise ApiError(400, "date_range_invalid", "date_from must be before date_to")
    if df is None and dt is None:
        today = clock.today()
        return today.replace(day=1), today.replace(day=calendar.monthrange(today.year, today.month)[1]), True
    if dt is None:
        dt = clock.today()
    return df, dt, False


def statement_paper(db: Session, company_id: int, date_from: Optional[str], date_to: Optional[str], user: User) -> dict:
    """Everything the document prints.

    The figures come from `insurance_service.statement()` - the same calculation the screen shows - so the paper can
    never print a balance the screen contradicts, and a change to how the balance is worked out moves both at once."""
    df, dt, defaulted = _period(date_from, date_to)
    data = insurance_service.statement(db, company_id, df.isoformat() if df else None, dt.isoformat(), user)

    customer_ar = {}
    claim_ids = [ln["claim_id"] for ln in data["lines"]]
    if claim_ids:
        rows = (db.query(SaleClaim.id, Customer.name_ar).join(Sale, Sale.id == SaleClaim.sale_id)
                .join(Customer, Customer.id == Sale.customer_id).filter(SaleClaim.id.in_(claim_ids)).all())
        customer_ar = {claim_id: (name_ar or "") for claim_id, name_ar in rows}

    allocated_ids = {a["claim_id"] for s in data["settlements"] for a in (s.get("allocations") or [])}
    invoices = {}
    if allocated_ids:
        invoices = {claim_id: number or "" for claim_id, number in
                    (db.query(SaleClaim.id, Sale.invoice_number).join(Sale, Sale.id == SaleClaim.sale_id)
                     .filter(SaleClaim.id.in_(allocated_ids)).all())}

    totals = {k: D(v) for k, v in data["totals"].items()}
    return {"company": data["company"], "from": df.isoformat() if df else None, "to": dt.isoformat(),
            "defaulted_period": defaulted,
            "lines": [{**ln, "customer_ar": customer_ar.get(ln["claim_id"], "")} for ln in data["lines"]],
            "settlements": data["settlements"], "claim_invoices": invoices,
            "totals": {"opening": totals["opening"], "claimed": totals["claimed"], "reversed": totals["reversed"],
                       "settled": totals["settled"], "closing": totals["closing"]},
            "printed_at": clock.now()}


def _period_arg(data: dict, lang: str) -> tuple:
    """The two ends of the period as the paper prints them, each formatted in the document's language. A statement
    with no dates covers the current month, and says so: an empty period is not something a company can file."""
    lab = _labels(lang)
    start = document_date(data.get("from"), lang) if data.get("from") else lab["from_start"]
    end = document_date(data.get("to"), lang)
    if data.get("defaulted_period"):
        end = f"{end} ({lab['current_month']})"
    return start, end


def period_label(data: dict, lang: str = "ar") -> str:
    """The period line, from the one shared function: the dates the user chose, each anchored to its own word so an
    Arabic range does not read backwards."""
    return report_period_text(_period_arg(data, lang), lang)


def statement_subtitle(data: dict, lang: str = "ar") -> str:
    lab = _labels(lang)
    company = data.get("company") or {}
    name = (company.get("name_ar") or company.get("name_en") or "") if not str(lang).lower().startswith("en") \
        else (company.get("name_en") or company.get("name_ar") or "")
    return f"{lab['company']}: {name}"


def _customer(line: dict, lang: str) -> str:
    if str(lang).lower().startswith("en"):
        return line.get("customer") or ""
    return line.get("customer_ar") or line.get("customer") or ""


def claims_rows(data: dict, lang: str = "ar") -> list:
    """The claims the period raised, each with what it was worth and what is left of it at the period's end."""
    rows = []
    for line in data.get("lines", []):
        rows.append([
            line.get("invoice_number") or "",
            document_date(line.get("date"), lang),
            _customer(line, lang),
            line.get("member_no") or "-",
            document_money(line.get("invoice_total", 0), lang),
            document_digits(f"{D(line.get('coverage_pct') or 0):.0f}%", lang),
            document_money(line.get("company_share", 0), lang),
            document_money(line.get("reversed", 0), lang),
            document_money(line.get("settled", 0), lang),
            document_money(line.get("outstanding", 0), lang),
        ])
    return rows


def settlements_rows(data: dict, lang: str = "ar") -> list:
    """The money the company paid inside the period, and which invoices it was applied to."""
    lab = _labels(lang)
    invoices = data.get("claim_invoices") or {}
    rows = []
    for s in data.get("settlements", []):
        applied = " · ".join(f"{invoices.get(a['claim_id'], '#' + str(a['claim_id']))}: {document_money(a['amount'], lang)}"
                             for a in (s.get("allocations") or []))
        rows.append([
            document_date((s.get("created_at") or "")[:10], lang),
            s.get("reference") or "-",
            lab["methods"].get(s.get("method") or "", s.get("method") or ""),
            document_money(s.get("amount", 0), lang),
            applied or "-",
        ])
    return rows


def balance_rows(data: dict, lang: str = "ar") -> list:
    """The balance block, in the order it is read: what was owed, what moved it, what is owed now."""
    lab = _labels(lang)
    t = data.get("totals") or {}
    # no +, - or = in front of these words: a neutral sign before an Arabic word is a bidi problem of its own, and
    # the equation line under the block already states the arithmetic. Each row says what it is and what it moved.
    return [(lab["opening"], D(t.get("opening") or 0)),
            (lab["claimed"], D(t.get("claimed") or 0)),
            (lab["reversed"], D(t.get("reversed") or 0)),
            (lab["settled"], D(t.get("settled") or 0)),
            (lab["closing"], D(t.get("closing") or 0))]


def _section_heading(text: str, lang: str, rtl: bool) -> Paragraph:
    use_font = _register_fonts()
    style = ParagraphStyle("sec", fontName="PCSans-Bold" if use_font else "Helvetica-Bold", fontSize=10.5, leading=14,
                           alignment=TA_RIGHT if rtl else TA_LEFT, textColor=colors.HexColor("#0f172a"))
    return _cell(text, style, use_font)


def _cell(value, style, use_font: bool) -> Paragraph:
    text = str(value)
    if use_font and re.search(r"[\u0600-\u06FF]", text):
        return RtlParagraph(text, style, _escape)
    return Paragraph(_escape(shape_ar(text) if style.alignment == TA_RIGHT else text), style)


def _section_table(headers: list, rows: list, widths: list, rtl: bool) -> Table:
    """A table under the main one, in the same dress: the report builder draws one table per page, and a statement
    lists its claims, the settlements that paid them and the balance the period moved."""
    use_font = _register_fonts()
    base = "PCSans" if use_font else "Helvetica"
    bold = "PCSans-Bold" if use_font else "Helvetica-Bold"
    align = TA_RIGHT if rtl else TA_LEFT
    head_style = ParagraphStyle("h2", fontName=bold, fontSize=8.5, leading=11, alignment=align, textColor=colors.white)
    cell_style = ParagraphStyle("c2", fontName=base, fontSize=8.5, leading=11, alignment=align)
    head = [_cell(h, head_style, use_font) for h in headers]
    body = [[_cell(c, cell_style, use_font) for c in r] for r in rows]
    if rtl:
        head.reverse()
        for r in body:
            r.reverse()
        widths = list(reversed(widths))
    tb = Table([head] + body, colWidths=widths, repeatRows=1)
    tb.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return tb


def _balance_table(rows: list, lang: str, rtl: bool, width: float) -> Table:
    """The balance block: what was owed, what moved it, what is owed now, with the closing row carrying the answer."""
    use_font = _register_fonts()
    base = "PCSans" if use_font else "Helvetica"
    bold = "PCSans-Bold" if use_font else "Helvetica-Bold"
    align = TA_RIGHT if rtl else TA_LEFT
    plain = ParagraphStyle("b", fontName=base, fontSize=10, leading=14, alignment=align)
    strong = ParagraphStyle("bs", parent=plain, fontName=bold, fontSize=11.5, leading=15)
    num = ParagraphStyle("bn", parent=plain, fontName=bold, fontSize=10.5, leading=14)
    num_last = ParagraphStyle("bnl", parent=num, fontSize=11.5)
    body = []
    for i, (label, amount) in enumerate(rows):
        last = i == len(rows) - 1
        pair = [_cell(label, strong if last else plain, use_font),
                _cell(document_money(amount, lang), num_last if last else num, use_font)]
        body.append(pair[::-1] if rtl else pair)
    tb = Table(body, colWidths=[width - 240, 240])
    tb.setStyle(TableStyle([
        ("LINEBELOW", (0, 0), (-1, -2), 0.4, colors.HexColor("#cbd5e1")),
        ("BACKGROUND", (0, len(body) - 1), (-1, len(body) - 1), colors.HexColor("#e6f4f1")),
        ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#0f766e")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return tb


def statement_pdf(db: Session, company_id: int, date_from: Optional[str], date_to: Optional[str], lang: str,
                  user: User) -> bytes:
    """The statement the pharmacy hands the company: the screen's own figures, the pharmacy's identity above them,
    the period it covers, the settlements that paid the claims, the balance the period moved, and a line to sign.

    The page, the letterhead, the period line and the signature all come from `build_pdf_report`; this module only
    says what a statement contains, so the paper cannot grow a second letterhead that drifts from the receipts."""
    data = statement_paper(db, company_id, date_from, date_to, user)
    lang = "en" if str(lang).lower().startswith("en") else "ar"
    lab = _labels(lang)
    use_font = _register_fonts()
    rtl = lang == "ar" and use_font
    width = 841.89 - 56  # landscape A4, less the report margins

    sections = [_section_heading(lab["settlements"], lang, rtl)]
    settle_widths = [round(width * f, 2) for f in (0.10, 0.20, 0.11, 0.11, 0.48)]
    srows = settlements_rows(data, lang)
    if srows:
        sections.append(_section_table(lab["settle_headers"], srows, settle_widths, rtl))
    else:
        sections.append(_note(lab["no_settlements"], use_font, rtl))
    sections += [Spacer(1, 12), _section_heading(lab["balance"], lang, rtl),
                 _balance_table(balance_rows(data, lang), lang, rtl, width),
                 Spacer(1, 3), _note(lab["equation"], use_font, rtl)]

    settings = get_settings_dict(db)
    branch = db.get(Branch, user.branch_id) if getattr(user, "branch_id", None) else None
    return build_pdf_report(lab["title"], statement_subtitle(data, lang), lab["claims_headers"], claims_rows(data, lang),
                            lang=lang,
                            # who issued the paper, from the one shared block every document that leaves the
                            # building prints
                            identity=pharmacy_identity(settings, branch, lang),
                            period=_period_arg(data, lang),
                            signature=[report_signature_text(lang), lab["stamp"]],
                            after=sections or None,
                            # the pharmacy issues the statement, so it prints first and the company is named under it
                            party_after_identity=True)


def _note(text: str, use_font: bool, rtl: bool) -> Paragraph:
    style = ParagraphStyle("note", fontName="PCSans" if use_font else "Helvetica", fontSize=9, leading=12,
                           alignment=TA_RIGHT if rtl else TA_LEFT, textColor=colors.HexColor("#64748b"))
    return _cell(text, style, use_font)
