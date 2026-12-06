"""PDF output: the RTL text shaper, the report table builder, and the sale and return receipts.
Moved out of shared/services.py so the ORM helpers and the PDF stack do not share a module; services.py
re-exports every name here, so existing imports keep working."""
import io
import re
import sys
from decimal import Decimal
from pathlib import Path
from typing import List, Optional

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import Sale
from app.shared.values import D


def _resolve_font_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "app" / "shared" / "fonts"
    return Path(__file__).resolve().parent / "fonts"


_FONT_DIR = _resolve_font_dir()
_FONT_READY: Optional[bool] = None
_AR_READY: Optional[bool] = None


def _register_fonts() -> bool:
    """Register a font with Arabic and Latin glyphs. False when the files are missing."""
    global _FONT_READY
    if _FONT_READY is None:
        font_dir = _resolve_font_dir() if (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")) else _FONT_DIR
        try:
            pdfmetrics.registerFont(TTFont("PCSans", str(font_dir / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("PCSans-Bold", str(font_dir / "DejaVuSans-Bold.ttf")))
            pdfmetrics.registerFontFamily("PCSans", normal="PCSans", bold="PCSans-Bold")
            _FONT_READY = True
        except Exception:
            _FONT_READY = False
    return _FONT_READY


def _register_arabic_fonts() -> bool:
    """Register the Arabic-capable family (Amiri, OFL: Arabic and Latin in one file).

    DejaVuSans, the Latin family above, carries no Arabic glyph at all, so an Arabic slip printed with it came out
    with the letters missing whatever the string said: the font was the defect, not the translation (#1497).
    """
    global _AR_READY
    if _AR_READY is None:
        font_dir = _resolve_font_dir() if (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")) else _FONT_DIR
        try:
            pdfmetrics.registerFont(TTFont("PCAr", str(font_dir / "Amiri-Regular.ttf")))
            pdfmetrics.registerFont(TTFont("PCAr-Bold", str(font_dir / "Amiri-Bold.ttf")))
            pdfmetrics.registerFontFamily("PCAr", normal="PCAr", bold="PCAr-Bold")
            _AR_READY = True
        except Exception:
            _AR_READY = False
    return _AR_READY


def shape_ar(text: str) -> str:
    """Join Arabic letters and put mixed Arabic/Latin text into visual order for the PDF."""
    text = str(text)
    if not re.search(r"[\u0600-\u06FF]", text):
        return text
    # Keep dates, times and amounts as one left-to-right run so 2026-11-27 does not flip.
    text = re.sub(r"\d[\d:\-/.,]*", lambda m: "\u200e" + m.group() + "\u200e", text)
    # Force an RTL paragraph: with auto detection, a string that starts with a number
    # (e.g. "3 مرة، 25 دقيقة") resolves LTR and the units end up before their numbers.
    return get_display(arabic_reshaper.reshape(text), base_dir="R").replace("\u200e", "")


def _escape(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def wrap_logical(text: str, max_width: float, font: str, size: float) -> list[str]:
    """Break text into lines on spaces in READING order, measuring each candidate line as it will be drawn.
    Breaking has to happen before the Arabic text is put in visual order: wrapping the already reversed string
    puts the first words of a cell on the last line ("الفرع" under "الرئيسي - مدينة نصر")."""
    words = str(text).split(" ")
    lines: list[str] = []
    cur = ""
    for w in words:
        cand = f"{cur} {w}" if cur else w
        if cur and pdfmetrics.stringWidth(shape_ar(cand), font, size) > max_width:
            lines.append(cur)
            cur = w
        else:
            cur = cand
    lines.append(cur)
    return lines


class RtlParagraph(Paragraph):
    """Paragraph for Arabic text: lines are chosen in reading order, then each line is shaped and ordered on its own."""

    def __init__(self, text, style, esc=lambda t: t):
        self._logical, self._esc = str(text), esc
        super().__init__(esc(shape_ar(self._logical)), style)

    def wrap(self, availWidth, availHeight):
        st = self.style
        lines = wrap_logical(self._logical, availWidth - st.leftIndent - st.rightIndent, st.fontName, st.fontSize)
        Paragraph.__init__(self, "<br/>".join(self._esc(shape_ar(ln)) for ln in lines), st)
        return Paragraph.wrap(self, availWidth, availHeight)


def build_pdf_report(title: str, subtitle: str, headers: List[str], rows: List[List[str]], lang: str = "en",
                     notes: Optional[List[str]] = None) -> bytes:
    latin_font = _register_fonts()
    ar_font = lang == "ar" and _register_arabic_fonts()
    use_font = latin_font or ar_font
    rtl = lang == "ar" and use_font
    if ar_font:
        base_font, bold_font = "PCAr", "PCAr-Bold"
    else:
        base_font = "PCSans" if latin_font else "Helvetica"
        bold_font = "PCSans-Bold" if latin_font else "Helvetica-Bold"
    buf = io.BytesIO()
    wide = len(headers) >= 9  # payroll/attendance sheets: landscape and smaller type so headers do not wrap
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4) if wide else A4, leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=28)
    styles = getSampleStyleSheet()
    align = TA_RIGHT if rtl else TA_LEFT
    title_style = ParagraphStyle("t", parent=styles["Title"], fontName=bold_font, alignment=TA_RIGHT if rtl else TA_CENTER)
    sub_style = ParagraphStyle("s", parent=styles["Normal"], fontName=base_font, alignment=align)
    cell_style = ParagraphStyle("c", parent=styles["Normal"], fontName=base_font, fontSize=7.5 if wide else 8.5, leading=10 if wide else 11, alignment=align)
    head_style = ParagraphStyle("h", parent=cell_style, fontName=bold_font, fontSize=7.5 if wide else 9, textColor=colors.white)

    def fmt(x) -> str:
        return _escape(shape_ar(x) if rtl else x)

    def para(x, style):
        # An Arabic cell is shaped and ordered whatever the report's language: the receipts and several exports
        # are built in English, but a medicine or pharmacy name can still be Arabic, and unshaped Arabic prints
        # as disconnected letters in reverse order (unreadable).
        if use_font and re.search(r"[\u0600-\u06FF]", str(x)):
            return RtlParagraph(x, style, _escape)
        return Paragraph(fmt(x), style)

    elements = [
        Paragraph(f"<b>{fmt(title)}</b>", title_style) if (not use_font and not rtl) else para(title, title_style),
        para(subtitle, sub_style),
        Spacer(1, 14),
    ]
    head = [para(h, head_style) for h in headers]
    body = [[para(c, cell_style) for c in r] for r in rows]
    if rtl:
        head.reverse()
        for r in body:
            r.reverse()
    table = Table([head] + body, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 3 if wide else 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3 if wide else 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(table)
    if notes:
        # lines under the table, in the report's language and alignment: the receipt's customer, its on-account
        # amount and the balance that customer now stands at (#1497)
        note_style = ParagraphStyle("n", parent=styles["Normal"], fontName=base_font, fontSize=9, leading=13, alignment=align)
        elements.append(Spacer(1, 12))
        for note in notes:
            elements.append(para(note, note_style))
    doc.build(elements)
    return buf.getvalue()


_UNIT_WORDS = {"box": ("box", "boxes"), "strip": ("strip", "strips"), "tablet": ("tablet", "tablets")}


def unit_qty(quantity, unit) -> str:
    """The count with its unit spelled out: "5" alone cannot say 5 boxes of 20 or 5 strips of 10."""
    one, many = _UNIT_WORDS.get((unit or "box").strip().lower(), (unit or "box", unit or "box"))
    return f"{quantity} {one if quantity == 1 else many}"


_RECEIPT_ROWS_AR = {
    "subtotal": "الإجمالي الفرعي", "discount": "الخصم", "tax": "الضريبة", "total": "الإجمالي",
    "wallet_fee": "رسوم المحفظة", "insurer": "تغطية التأمين", "customer_share": "على العميل",
    "paid": "المدفوع / الباقي", "on_account": "على الحساب", "collected": "المحصّل عند الباب",
    "to_collect": "يُحصَّل عند الباب", "refunded_cash": "المرتجع نقدًا", "debt_cancelled": "دين ملغي",
}
_UNIT_WORDS_AR = {"box": ("علبة", "علب"), "strip": ("شريط", "شرايط"), "tablet": ("قرص", "أقراص")}


def _unit_qty_ar(quantity, unit) -> str:
    one, many = _UNIT_WORDS_AR.get((unit or "box").strip().lower(), (unit or "box", unit or "box"))
    return f"{quantity} {one if quantity == 1 else many}"


def _sale_receipt_rows(sale, lang: str = "en") -> List[List[str]]:
    """The receipt's table rows (the PDF builder and the tests share them), in the caller's language."""
    ar = lang == "ar"

    def lab(key: str, en: str) -> str:
        return _RECEIPT_ROWS_AR[key] if ar else en

    def unit(quantity, u) -> str:
        return _unit_qty_ar(quantity, u) if ar else unit_qty(quantity, u)

    def name(it) -> str:
        return (getattr(it, "medicine_name_ar", "") or it.medicine_name_en) if ar else it.medicine_name_en

    money_tail = " ج.م" if ar else " EGP"
    rows = [
        [
            name(it),
            it.batch_number or "-",
            unit(it.quantity, getattr(it, "unit", None)),
            f"{it.unit_price:.2f}",
            f"{it.line_total:.2f}",
        ]
        for it in sale.items
    ]
    rows.append(["", "", "", lab("subtotal", "Subtotal"), f"{sale.subtotal:.2f}"])
    if sale.discount_amount > 0:
        rows.append(["", "", "", lab("discount", "Discount"), f"-{sale.discount_amount:.2f}"])
    if sale.tax_amount > 0:
        rows.append(["", "", "", lab("tax", "Tax"), f"{sale.tax_amount:.2f}"])
    rows.append(["", "", "", lab("total", "TOTAL"), f"{sale.total_amount:.2f}{money_tail}"])
    wallet_fee = D(getattr(sale, "wallet_fee", 0) or 0)
    if wallet_fee > 0:
        # a wallet payment carries the provider's fee on top of the bill (settings wallet_fee_pct): without its own
        # line the receipt shows the customer handing over more than the total with nothing explaining the extra
        rows.append(["", "", "", lab("wallet_fee", "Wallet fee"), f"{wallet_fee:.2f}"])
    claim = getattr(sale, "claim", None)
    if claim is not None:
        company = claim.company
        company_name = ((getattr(company, "name_ar", "") or company.name_en) if ar else company.name_en) if company else ""
        rows.append(["", "", "", f"{lab('insurer', 'Insurer share')} ({company_name}, {claim.coverage_pct:.0f}%)", f"{claim.company_share:.2f}"])
        rows.append(["", "", "", lab("customer_share", "Customer share"), f"{claim.customer_share:.2f}"])
        rows.append(["", "", "", lab("paid", "Customer paid / Change"), f"{sale.amount_paid - claim.company_share:.2f} / {sale.change_amount:.2f}"])
    else:
        rows.append(["", "", "", lab("paid", "Paid / Change"), f"{sale.amount_paid:.2f} / {sale.change_amount:.2f}"])
    # a bill paid across two rails names each one and its amount: with only the total, the whole bill reads as the
    # rail the sale is stored under (its largest leg) and the customer's card payment appears nowhere
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        for method, amount in legs:
            label = _AR_PAYMENT.get(method.lower(), method) if ar else method.capitalize()
            rows.append(["", "", "", label, f"{amount:.2f}"])
    if claim is None and sale.payment_method == "credit":
        # a credit sale leaves part of the bill on the customer's account: the receipt says how much, instead of
        # leaving him to subtract what he paid from the total
        owed = max(Decimal("0"), D(sale.total_amount) - (D(sale.amount_paid) - D(sale.change_amount or 0)))
        if owed > 0:
            rows.append(["", "", "", lab("on_account", "On account"), f"{owed:.2f}"])
    if getattr(sale, "cash_at_door", False) and (sale.delivery_status or "") not in ("failed", "cancelled"):
        # the driver collects this invoice at the door: the paper has to say how much he must bring back, and once
        # it is delivered, what he actually collected and the shortfall the customer now owes
        total = D(sale.total_amount)
        collected = max(Decimal("0"), D(sale.delivery_collected or 0))
        if sale.delivery_status == "delivered":
            rows.append(["", "", "", lab("collected", "Collected at the door"), f"{collected:.2f}"])
            if total - collected > 0 and sale.payment_method != "credit":  # a credit sale already shows its debt above
                rows.append(["", "", "", lab("on_account", "On account"), f"{total - collected:.2f}"])
        else:
            rows.append(["", "", "", lab("to_collect", "To collect at the door"), f"{max(Decimal('0'), total - collected):.2f}"])
    if sale.status == "refunded" and getattr(sale, "refund_debt_cancelled", None) is not None:
        # a paid-then-refunded customer gets his money back; only the still-unpaid remainder cancelled debt,
        # and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(sale.refund_debt_cancelled)
        rows.append(["", "", "", lab("refunded_cash", "Refunded in cash"), f"{D(sale.total_amount) - cancelled:.2f}"])
        if cancelled > 0:
            rows.append(["", "", "", lab("debt_cancelled", "Debt cancelled"), f"{cancelled:.2f}"])
    return rows


def _refund_label(ret) -> str:
    """The rail a return went back on; a split-tender sale's return lists each rail with its amount."""
    import json
    try:
        rails = json.loads(ret.rails) if getattr(ret, "rails", None) else None
    except ValueError:
        rails = None
    if rails:
        return " + ".join(f"{m.upper()} {D(v):.2f}" for m, v in rails.items())
    return (ret.refund_method or "cash").upper()


def _return_receipt_rows(ret) -> List[List[str]]:
    """The return receipt's table rows (the PDF builder and the tests share them)."""
    rows = [
        [
            i.medicine.name_en if i.medicine else "",
            i.unit or "box",
            str(i.quantity),
            f"{i.unit_price:.2f}",
            f"{i.amount:.2f}",
        ]
        for i in ret.items
    ]
    rows.append(["", "", "", "Refund total", f"{ret.refund_amount:.2f} EGP"])
    if getattr(ret, "company_part", None) and D(ret.company_part) > 0:
        rows.append(["", "", "", "Insurer share", f"{D(ret.company_part):.2f}"])
    if getattr(ret, "debt_part", None) is not None:
        # paid-then-returned: the customer gets back what he actually paid; only the still-unpaid remainder
        # cancelled debt, and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(ret.debt_part)
        rows.append(["", "", "", "Refunded in cash", f"{D(ret.refund_amount) - D(ret.company_part or 0) - cancelled:.2f}"])
        if cancelled > 0:
            rows.append(["", "", "", "Debt cancelled", f"{cancelled:.2f}"])
    return rows


def build_return_receipt_pdf(ret, settings: dict[str, str]) -> bytes:
    pharmacy_name = settings.get("pharmacy_name_en", "PharmaCore Pharmacy")
    headers = ["Medicine", "Unit", "Qty", "Price (EGP)", "Amount (EGP)"]
    rows = _return_receipt_rows(ret)
    invoice = ret.sale.invoice_number if ret.sale else ""
    subtitle = (
        f"Return: RET-{ret.id:05d} | Invoice: {invoice} | Date: {ret.created_at.strftime('%Y-%m-%d %H:%M')} | "
        f"Refund: {_refund_label(ret)}"
    )
    return build_pdf_report(f"{pharmacy_name} — Return Receipt", subtitle, headers, rows)


def payment_label(sale) -> str:
    """How the bill was paid, on the receipt's header line: every rail of a split tender, not only the largest."""
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        return " + ".join(method.upper() for method, _ in legs)
    return (sale.payment_method or "cash").upper()


_RECEIPT_AR = {
    "suffix": "إيصال بيع",
    "headers": ["الدواء", "التشغيلة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"],
    "invoice": "فاتورة", "date": "التاريخ", "payment": "الدفع", "status": "الحالة",
    "customer": "العميل", "on_account": "على الحساب", "balance": "الرصيد الحالي على العميل", "egp": "ج.م",
}
_AR_PAYMENT = {"cash": "نقدي", "card": "فيزا", "instapay": "إنستاباي", "wallet": "محفظة", "credit": "آجل",
               "insurance": "تأمين"}
_AR_STATUS = {"completed": "مكتملة", "refunded": "مرتجعة", "partially_refunded": "مرتجعة جزئيًا",
              "cancelled": "ملغاة", "void": "ملغاة", "pending": "معلقة"}


def _ar_payment(sale) -> str:
    """The rails a sale was paid on, in Arabic, the way the header line prints them in English."""
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        return " + ".join(_AR_PAYMENT.get(method.lower(), method) for method, _ in legs)
    method = (sale.payment_method or "cash").lower()
    return _AR_PAYMENT.get(method, method)


def _credit_notes(sale, lang: str) -> List[str]:
    """What a credit slip says beyond this invoice: who owes it, and what the account stands at.

    The balance is the customer's balance now, which is the truth at print time; on a reprint of an old invoice it is
    labelled as the current balance rather than presented as the day of the sale (#1497).
    """
    customer = getattr(sale, "customer", None)
    if customer is None:
        return []
    on_account = max(D("0"), D(sale.total_amount) - D(sale.amount_paid))
    if (sale.payment_method or "") != "credit" and on_account <= 0:
        return []
    ar = lang == "ar"
    name = ((getattr(customer, "name_ar", "") or customer.name_en) if ar
            else (customer.name_en or getattr(customer, "name_ar", "")))
    phone = (customer.phone or "").strip()
    notes = [f"{_RECEIPT_AR['customer']}: {name}" + (f" — {phone}" if phone else "")] if ar \
        else [f"Customer: {name}" + (f" — {phone}" if phone else "")]
    if on_account > 0:
        notes.append(f"{_RECEIPT_AR['on_account']}: {on_account:.2f} {_RECEIPT_AR['egp']}" if ar
                     else f"On account: {on_account:.2f} EGP")
    balance = getattr(customer, "debt_balance", None)
    if balance is not None:
        notes.append(f"{_RECEIPT_AR['balance']}: {D(balance):.2f} {_RECEIPT_AR['egp']}" if ar
                     else f"Balance on the customer now: {D(balance):.2f} EGP")
    return notes


def receipt_text(sale: Sale, settings: dict[str, str], lang: str = "en") -> dict:
    """Every word the printed sale receipt carries, in the language the caller asked for.

    Split out from the PDF so the sentences can be tested without parsing a document: what a customer keeps has to
    name the shop, the rail, and on a credit sale the customer and the balance (#1497).
    """
    ar = lang == "ar"
    name_en = settings.get("pharmacy_name_en", "PharmaCore Pharmacy")
    name = (settings.get("pharmacy_name_ar") or name_en) if ar else name_en
    when = sale.created_at.strftime("%Y-%m-%d %H:%M")
    if ar:
        status = _AR_STATUS.get((sale.status or "").lower(), sale.status or "")
        subtitle = (f"{_RECEIPT_AR['invoice']}: {sale.invoice_number} | {_RECEIPT_AR['date']}: {when} | "
                    f"{_RECEIPT_AR['payment']}: {_ar_payment(sale)} | {_RECEIPT_AR['status']}: {status}")
        return {"title": f"{name} — {_RECEIPT_AR['suffix']}", "subtitle": subtitle,
                "headers": list(_RECEIPT_AR["headers"]), "rows": _sale_receipt_rows(sale, "ar"),
                "notes": _credit_notes(sale, "ar")}
    subtitle = (
        f"Invoice: {sale.invoice_number} | Date: {when} | "
        f"Payment: {payment_label(sale)} | Status: {sale.status.upper()}"
    )
    return {"title": f"{name} — Sales Receipt", "subtitle": subtitle,
            "headers": ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"],
            "rows": _sale_receipt_rows(sale, "en"), "notes": _credit_notes(sale, "en")}


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str], lang: str = "en") -> bytes:
    text = receipt_text(sale, settings, lang)
    return build_pdf_report(text["title"], text["subtitle"], text["headers"], text["rows"], lang=lang,
                            notes=text["notes"])
