"""PDF output: the RTL text shaper, the report table builder, and the sale and return receipts.
Moved out of shared/services.py so the ORM helpers and the PDF stack do not share a module; services.py
re-exports every name here, so existing imports keep working."""
import io
import re
import sys
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import List, Optional

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics, ttfonts
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import Sale
from app.shared.print_format import document_datetime, document_digits, document_money
from app.shared.values import D


def _resolve_font_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "app" / "shared" / "fonts"
    return Path(__file__).resolve().parent / "fonts"


_FONT_DIR = _resolve_font_dir()
_FONT_READY: Optional[bool] = None


def _register_fonts() -> bool:
    """Register a font with Arabic and Latin glyphs. False when the files are missing."""
    global _FONT_READY
    if _FONT_READY is None:
        font_dir = _resolve_font_dir() if (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")) else _FONT_DIR
        try:
            pdfmetrics.registerFont(TTFont("PCSans", str(font_dir / "DejaVuSans.ttf")))
            pdfmetrics.registerFont(TTFont("PCSans-Bold", str(font_dir / "DejaVuSans-Bold.ttf")))
            pdfmetrics.registerFontFamily("PCSans", normal="PCSans", bold="PCSans-Bold")
            _install_logical_tounicode()
            _FONT_READY = True
        except Exception:
            _FONT_READY = False
    return _FONT_READY


def _install_logical_tounicode() -> None:
    """Point the PDF's ToUnicode map at the Arabic letters, not the shaped forms.

    The shaper hands reportlab Arabic Presentation Forms-B (U+FE70..U+FEFF) and the lam-alef ligatures. reportlab
    writes its ToUnicode CMap straight from those codes, so anything that reads the text back out of the PDF - a
    copy from the receipt, a screen reader, or a test that extracts the page - gets U+FEFB and friends instead of
    "لا", and plain Arabic never appears. NFKC takes every presentation form back to the letters it stands for, so
    the CMap points at the logical characters. The glyphs on the page are untouched: this only changes the map from
    the drawn code back to text."""
    if getattr(ttfonts, "_pc_logical_tounicode", False):
        return
    def _utf16(text: str) -> str:
        return text.encode("utf-16-be").hex().upper()
    def make(fontname: str, subset) -> str:
        cmap = [
            "/CIDInit /ProcSet findresource begin",
            "12 dict begin",
            "begincmap",
            "/CIDSystemInfo",
            "<< /Registry (%s)" % fontname,
            "/Ordering (%s)" % fontname,
            "/Supplement 0",
            ">> def",
            "/CMapName /%s def" % fontname,
            "/CMapType 2 def",
            "1 begincodespacerange",
            "<00> <%02X>" % (len(subset) - 1),
            "endcodespacerange",
            "%d beginbfchar" % len(subset),
        ] + [
            "<%02X> <%s>" % (i, _utf16(unicodedata.normalize("NFKC", chr(v))))
            for i, v in enumerate(subset)
        ] + [
            "endbfchar",
            "endcmap",
            "CMapName currentdict /CMap defineresource pop",
            "end",
            "end",
        ]
        return "\n".join(cmap)
    ttfonts.makeToUnicodeCMap = make
    ttfonts._pc_logical_tounicode = True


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


_FIGURE = re.compile(r"^\s*[+-]?[0-9\u0660-\u0669][0-9\u0660-\u0669.,\u066c\u066b]*\s*%?\s*$")


def _is_figure(cell) -> bool:
    """A number, a count or a percentage: the cells that print in the larger figure style. A date keeps the normal
    size, since its slashes make it a word rather than a figure."""
    return bool(_FIGURE.match(str(cell)))


def build_pdf_report(title: str, subtitle: str, headers: List[str], rows: List[List[str]], lang: str = "en") -> bytes:
    use_font = _register_fonts()
    rtl = lang == "ar" and use_font
    base_font = "PCSans" if use_font else "Helvetica"
    bold_font = "PCSans-Bold" if use_font else "Helvetica-Bold"
    buf = io.BytesIO()
    wide = len(headers) >= 9  # payroll/attendance sheets: landscape and smaller type so headers do not wrap
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4) if wide else A4, leftMargin=28, rightMargin=28, topMargin=32, bottomMargin=28)
    styles = getSampleStyleSheet()
    align = TA_RIGHT if rtl else TA_LEFT
    title_style = ParagraphStyle("t", parent=styles["Title"], fontName=bold_font, alignment=TA_RIGHT if rtl else TA_CENTER)
    sub_style = ParagraphStyle("s", parent=styles["Normal"], fontName=base_font, alignment=align)
    cell_style = ParagraphStyle("c", parent=styles["Normal"], fontName=base_font, fontSize=7.5 if wide else 8.5, leading=10 if wide else 11, alignment=align)
    head_style = ParagraphStyle("h", parent=cell_style, fontName=bold_font, fontSize=7.5 if wide else 9, textColor=colors.white)
    # A figure is read before the word beside it: at 8.5pt Arabic-Indic ٥ (a small circle) and ٠ (a dot) are the same
    # shape, so a closing sheet's count column can be read as "no sales" on a day with five. A numeric cell prints
    # larger and semibold, the same idea as the screen's amount style.
    num_style = ParagraphStyle("n", parent=cell_style, fontName=bold_font, fontSize=10.5 if wide else 12,
                               leading=13 if wide else 15)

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
    body = [[para(c, num_style if _is_figure(c) else cell_style) for c in r] for r in rows]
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
    doc.build(elements)
    return buf.getvalue()


_UNIT_WORDS = {"box": ("box", "boxes"), "strip": ("strip", "strips"), "tablet": ("tablet", "tablets")}


def unit_qty(quantity, unit) -> str:
    """The count with its unit spelled out: "5" alone cannot say 5 boxes of 20 or 5 strips of 10."""
    one, many = _UNIT_WORDS.get((unit or "box").strip().lower(), (unit or "box", unit or "box"))
    return f"{quantity} {one if quantity == 1 else many}"


def _qty_text(q) -> str:
    """A quantity with no trailing zeros: 1, 12, 0.5."""
    return format(D(str(q)).normalize(), "f")


def sold_unit_qty(it) -> str:
    """What the customer bought, in the unit the cashier rang, with the tablet count beside a strip.

    A line sold before the unit was recorded (sold_unit NULL) prints the tablet basis, exactly as it did before."""
    sold = (getattr(it, "sold_unit", None) or "").strip().lower()
    qty = getattr(it, "sold_quantity", None)
    if not sold or qty is None:
        return unit_qty(it.quantity, getattr(it, "unit", None))
    q = D(str(qty))
    plural = "" if q == 1 else "s"
    if sold == "strip":
        tps = int(getattr(it, "tablets_per_strip", 0) or 0)
        if tps:
            return f"{_qty_text(q)} strip{plural} ({_qty_text(q * tps)} tablets)"
    return f"{_qty_text(q)} {sold}{plural}"


def sold_unit_price_text(it) -> str:
    """The price of one unit as rung, at the precision that makes the printed row multiply out.

    A tablet line of a 36.50 box is 1.5208 a tablet. Printed as 1.52, twelve tablets read 18.24 against an amount of
    18.25, and the customer is left holding a slip that does not add up. The stored figures are right, so the paper
    prints the price at the precision that makes its own row true; a line whose amount carries a discount cannot be
    made true by precision, and that one keeps its two decimals."""
    price = getattr(it, "sold_unit_price", None)
    if price is None:
        return f"{it.unit_price:.2f}"  # a line sold before the unit was recorded prints exactly as it did
    per = D(str(price))
    q = D(str(getattr(it, "sold_quantity", None) or getattr(it, "quantity", None) or 0))
    amount = D(str(it.line_total or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    two = per.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q <= 0 or (two * q).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == amount:
        return f"{two:.2f}"
    four = per.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if (four * q).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == amount:
        return f"{four:.4f}"
    # a price stored already rounded (1.52 for a tablet of a 36.50 box) cannot be made true by printing it wider:
    # the row's own share is what the customer paid per unit, and that one multiplies out
    share = (amount / q).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if (share * q).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == amount:
        return f"{share:.4f}"
    return f"{two:.2f}"


def _sale_receipt_rows(sale) -> List[List[str]]:
    """The receipt's table rows (the PDF builder and the tests share them)."""
    rows = [
        [
            it.medicine_name_en,
            it.batch_number or "-",
            sold_unit_qty(it),
            sold_unit_price_text(it),
            f"{it.line_total:.2f}",
        ]
        for it in sale.items
    ]
    rows.append(["", "", "", "Subtotal", f"{sale.subtotal:.2f}"])
    if sale.discount_amount > 0:
        rows.append(["", "", "", "Discount", f"-{sale.discount_amount:.2f}"])
    if sale.tax_amount > 0:
        rows.append(["", "", "", "Tax", f"{sale.tax_amount:.2f}"])
    rows.append(["", "", "", "TOTAL", f"{sale.total_amount:.2f} EGP"])
    wallet_fee = D(getattr(sale, "wallet_fee", 0) or 0)
    if wallet_fee > 0:
        # a wallet payment carries the provider's fee on top of the bill (settings wallet_fee_pct): without its own
        # line the receipt shows the customer handing over more than the total with nothing explaining the extra
        rows.append(["", "", "", "Wallet fee", f"{wallet_fee:.2f}"])
    claim = getattr(sale, "claim", None)
    if claim is not None:
        rows.append(["", "", "", f"Insurer share ({claim.company.name_en if claim.company else ''}, {claim.coverage_pct:.0f}%)", f"{claim.company_share:.2f}"])
        rows.append(["", "", "", "Customer share", f"{claim.customer_share:.2f}"])
        rows.append(["", "", "", "Customer paid / Change", f"{sale.amount_paid - claim.company_share:.2f} / {sale.change_amount:.2f}"])
    else:
        rows.append(["", "", "", "Paid / Change", f"{sale.amount_paid:.2f} / {sale.change_amount:.2f}"])
    # a bill paid across two rails names each one and its amount: with only the total, the whole bill reads as the
    # rail the sale is stored under (its largest leg) and the customer's card payment appears nowhere
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        for method, amount in legs:
            rows.append(["", "", "", method.capitalize(), f"{amount:.2f}"])
    if claim is None and sale.payment_method == "credit":
        # a credit sale leaves part of the bill on the customer's account: the receipt says how much, instead of
        # leaving him to subtract what he paid from the total
        owed = max(Decimal("0"), D(sale.total_amount) - (D(sale.amount_paid) - D(sale.change_amount or 0)))
        if owed > 0:
            rows.append(["", "", "", "On account", f"{owed:.2f}"])
    if getattr(sale, "cash_at_door", False) and (sale.delivery_status or "") not in ("failed", "cancelled"):
        # the driver collects this invoice at the door: the paper has to say how much he must bring back, and once
        # it is delivered, what he actually collected and the shortfall the customer now owes
        total = D(sale.total_amount)
        collected = max(Decimal("0"), D(sale.delivery_collected or 0))
        if sale.delivery_status == "delivered":
            rows.append(["", "", "", "Collected at the door", f"{collected:.2f}"])
            if total - collected > 0 and sale.payment_method != "credit":  # a credit sale already shows its debt above
                rows.append(["", "", "", "On account", f"{total - collected:.2f}"])
        else:
            rows.append(["", "", "", "To collect at the door", f"{max(Decimal('0'), total - collected):.2f}"])
    if sale.status == "refunded" and getattr(sale, "refund_debt_cancelled", None) is not None:
        # a paid-then-refunded customer gets his money back; only the still-unpaid remainder cancelled debt,
        # and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(sale.refund_debt_cancelled)
        rows.append(["", "", "", "Refunded in cash", f"{D(sale.total_amount) - cancelled:.2f}"])
        if cancelled > 0:
            rows.append(["", "", "", "Debt cancelled", f"{cancelled:.2f}"])
    return rows


# The return receipt is handed to the customer, so it prints in the language it was asked for (#1768): the words
# here, the figures and the date through app.shared.print_format, the same rule every printed document follows.
_RETURN_RECEIPT_LABELS = {
    "en": {"title": "Return Receipt",
           "headers": ["Medicine", "Batch", "Unit", "Qty", "Price (EGP)", "Amount (EGP)"],
           "total": "Refund total", "insurer": "Insurer share", "cash": "Refunded in cash", "debt": "Debt cancelled",
           # the VAT inside the refund, the two lines #1802 prints above the refund total (#1767)
           "net": "Net", "vat": "VAT",
           "return": "Return", "invoice": "Invoice", "date": "Date", "refund": "Refund", "currency": "EGP",
           "units": {"box": "box", "strip": "strip", "tablet": "tablet"},
           "rails": {"cash": "CASH", "card": "CARD", "wallet": "WALLET", "instapay": "INSTAPAY", "bank": "BANK",
                     "cheque": "CHEQUE", "insurance": "INSURANCE"}},
    "ar": {"title": "إيصال مرتجع",
           "headers": ["الدواء", "الباتش", "الوحدة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"],
           "total": "إجمالي المرتجع", "insurer": "حصة شركة التأمين", "cash": "المرتجع كاش", "debt": "مديونية اتلغت",
           # the VAT inside the refund, the two lines #1802 prints above the refund total (#1767)
           "net": "صافي", "vat": "ضريبة القيمة المضافة",
           "return": "مرتجع", "invoice": "فاتورة", "date": "التاريخ", "refund": "طريقة الاسترداد", "currency": "ج.م",
           "units": {"box": "علبة", "strip": "شريط", "tablet": "قرص"},
           "rails": {"cash": "كاش", "card": "بطاقة", "wallet": "محفظة", "instapay": "إنستاباي", "bank": "تحويل بنكي",
                     "cheque": "شيك", "insurance": "تأمين"}},
}


def _receipt_labels(lang: str) -> dict:
    return _RETURN_RECEIPT_LABELS.get(lang, _RETURN_RECEIPT_LABELS["en"])


def _refund_label(ret, lang: str = "en") -> str:
    """The rail a return went back on; a split-tender sale's return lists each rail with its amount."""
    import json
    lab = _receipt_labels(lang)
    try:
        rails = json.loads(ret.rails) if getattr(ret, "rails", None) else None
    except ValueError:
        rails = None
    if rails:
        return " + ".join(f"{lab['rails'].get(str(m).lower(), str(m).upper())} {document_money(v, lang)}"
                          for m, v in rails.items())
    method = str(ret.refund_method or "cash")
    return lab["rails"].get(method.lower(), method.upper())


def refund_unit_price_text(amount, quantity) -> str:
    """The price of one returned unit, printed so the row multiplies out: price x quantity = amount.

    A returned strip of a 36.50 box refunds 18.25, so the row has to print 18.25 and not the sale line's stored price.
    It is derived from the money actually handed back, which also corrects rows written before the price was fixed.
    """
    q = D(str(quantity or 0))
    if q <= 0:
        return f"{D(str(amount or 0)):.2f}"
    per = D(str(amount or 0)) / q
    two = per.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if (two * q).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == D(str(amount)).quantize(Decimal("0.01")):
        return f"{two:.2f}"
    # a per-tablet share is a fraction of the box (1.5208): two decimals would leave the row a piastre short
    return f"{per.quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP):.4f}"


def return_batch_number(i) -> str:
    """The lot that physically came back, printed on the voucher so a line can be matched to a batch."""
    batch = getattr(i, "batch", None)
    return (getattr(batch, "batch_number", "") or "") if batch is not None else ""


def _return_receipt_rows(ret, lang: str = "en") -> List[List[str]]:
    """The return receipt's table rows (the PDF builder and the tests share them), in the language asked for."""
    lab = _receipt_labels(lang)
    money = lambda value: document_money(value, lang)  # noqa: E731 - one shape for every figure on the paper
    rows = [
        [
            (i.medicine.name_ar or i.medicine.name_en) if lang == "ar" and i.medicine else
            (i.medicine.name_en if i.medicine else ""),
            return_batch_number(i),
            lab["units"].get(str(i.unit or "box").lower(), str(i.unit or "box")),
            document_digits(str(i.quantity), lang),
            money(refund_unit_price_text(i.amount, i.quantity)),
            money(i.amount),
        ]
        for i in ret.items
    ]
    rows.append(["", "", "", "", lab["total"], f"{money(ret.refund_amount)} {lab['currency']}"])
    if getattr(ret, "company_part", None) and D(ret.company_part) > 0:
        rows.append(["", "", "", "", lab["insurer"], money(D(ret.company_part))])
    if getattr(ret, "debt_part", None) is not None:
        # paid-then-returned: the customer gets back what he actually paid; only the still-unpaid remainder
        # cancelled debt, and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(ret.debt_part)
        rows.append(["", "", "", "", lab["cash"], money(D(ret.refund_amount) - D(ret.company_part or 0) - cancelled)])
        if cancelled > 0:
            rows.append(["", "", "", "", lab["debt"], money(cancelled)])
    return rows


def return_receipt_document(ret, settings: dict[str, str], lang: str = "en") -> dict:
    """The return receipt's words and figures - what the PDF is built from, and what the tests read (#1768).

    A document handed to a customer prints in the language it was asked for: the words, the date and every figure
    through app.shared.print_format, so an Arabic credit note carries Arabic-Indic digits like the rest of the paper.
    """
    lab = _receipt_labels(lang)
    pharmacy_name = (settings.get("pharmacy_name_ar") if lang == "ar" else "") or settings.get(
        "pharmacy_name_en", "PharmaCore Pharmacy")
    invoice = ret.sale.invoice_number if ret.sale else ""
    subtitle = (
        f"{lab['return']}: RET-{ret.id:05d} | {lab['invoice']}: {invoice} | "
        f"{lab['date']}: {document_datetime(ret.created_at, lang)} | {lab['refund']}: {_refund_label(ret, lang)}"
    )
    return {"title": lab["title"], "pharmacy_name": pharmacy_name, "subtitle": subtitle,
            "headers": list(lab["headers"]), "rows": _return_receipt_rows(ret, lang)}


def build_return_receipt_pdf(ret, settings: dict[str, str], lang: str = "en") -> bytes:
    doc = return_receipt_document(ret, settings, lang)
    return build_pdf_report(f"{doc['pharmacy_name']} — {doc['title']}", doc["subtitle"], doc["headers"], doc["rows"],
                            lang=lang)


def payment_label(sale) -> str:
    """How the bill was paid, on the receipt's header line: every rail of a split tender, not only the largest."""
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        return " + ".join(method.upper() for method, _ in legs)
    return (sale.payment_method or "cash").upper()


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str]) -> bytes:
    pharmacy_name = settings.get("pharmacy_name_en", "PharmaCore Pharmacy")
    headers = ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"]
    rows = _sale_receipt_rows(sale)
    subtitle = (
        f"Invoice: {sale.invoice_number} | Date: {sale.created_at.strftime('%Y-%m-%d %H:%M')} | "
        f"Payment: {payment_label(sale)} | Status: {sale.status.upper()}"
    )
    return build_pdf_report(f"{pharmacy_name} — Sales Receipt", subtitle, headers, rows)
