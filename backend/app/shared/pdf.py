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
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics, ttfonts
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import Sale
from app.shared.print_format import document_datetime, document_digits, document_money
from app.shared.values import D, money_round, refund_tax as refund_tax_of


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
    the drawn code back to text.

    The map is built from the font's own `cmap` table, not from the order reportlab hands us its subset in: that
    order is reportlab's business and it moves between versions and interpreters, and a map built on it came out
    shifted on the CI runner (python 3.12, reportlab 5.1.3) while it read correctly locally (3.10, 5.1.0). A code
    the font cannot place, and a glyph that stands for no character - a ligature, an alternate form - is left out
    of the map rather than pointed at U+0000, which is what turned the extracted text into NULs."""
    if getattr(ttfonts, "_pc_logical_tounicode", False):
        return

    maps: dict = {}

    def _font_maps(fontname: str):
        """(character -> glyph id, glyph id -> character) as the font file itself declares them."""
        char_to_glyph = dict(getattr(pdfmetrics.getFont(fontname).face, "charToGlyph", {}) or {})
        glyph_to_char: dict = {}
        for code, glyph in char_to_glyph.items():
            # the lowest code wins where two share a glyph, so the map is the same whatever order the table is in
            if glyph not in glyph_to_char or code < glyph_to_char[glyph]:
                glyph_to_char[glyph] = code
        return char_to_glyph, glyph_to_char

    # reportlab hands the CMap builder the face name it embedded (`AAAAAA+DejaVuSans-Bold`), not the name the font
    # was registered under, so the maps are keyed by the face's own name and built once, here
    for _registered in ("PCSans", "PCSans-Bold"):
        try:
            face_name = pdfmetrics.getFont(_registered).face.name
            maps[face_name.decode() if isinstance(face_name, bytes) else face_name] = _font_maps(_registered)
        except Exception:
            continue

    def _utf16(text: str) -> str:
        return text.encode("utf-16-be").hex().upper()

    def make(fontname: str, subset) -> str:
        base = fontname.split("+")[-1]
        if base not in maps:
            return ""
        char_to_glyph, glyph_to_char = maps[base]
        pairs = []
        for code, value in enumerate(subset):
            value = int(value)
            char = chr(value) if value in char_to_glyph else (
                chr(glyph_to_char[value]) if value in glyph_to_char else None)
            if char is None:
                continue  # a glyph that stands for no character: leave it out, never a NUL
            pairs.append((code, unicodedata.normalize("NFKC", char)))
        if not pairs:
            pairs = [(i, unicodedata.normalize("NFKC", chr(int(v)))) for i, v in enumerate(subset)]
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
            "<00> <%02X>" % max(code for code, _char in pairs),
            "endcodespacerange",
            "%d beginbfchar" % len(pairs),
        ] + [
            "<%02X> <%s>" % (code, _utf16(char)) for code, char in pairs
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
    # Keep dates, times and amounts as one left-to-right run so 2026-11-27 does not flip. A leading sign belongs to
    # the run: "+" and "-" are neutral in bidi, so a phone printed as "+20 2 2274 8810" came out as "20 2 2274 8810+"
    # and a negative amount put its minus at the far end of the number.
    text = re.sub(r"[+\-]?\d[\d:\-/.,]*", lambda m: "\u200e" + m.group() + "\u200e", text)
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


def report_period_text(period: Optional[tuple], lang: str = "en") -> str:
    """The period line a document that leaves the building prints: a range, a single date, or an open end.

    `period` is (from, to) already formatted in the document's language by the caller, either side may be None."""
    if not period:
        return ""
    start, end = (list(period) + [None, None])[:2]
    start = str(start or "").strip()
    end = str(end or "").strip()
    ar = lang == "ar"
    if start and end:
        return f"الفترة: من {start} إلى {end}" if ar else f"Period: from {start} to {end}"
    if start:
        return f"التاريخ: {start}" if ar else f"Date: {start}"
    if end:
        return f"حتى {end}" if ar else f"Up to {end}"
    return ""


def report_signature_text(lang: str = "en") -> str:
    """A document handed to a supplier, a customer or an inspector carries a line to sign on."""
    return "التوقيع: ______________________________" if lang == "ar" else "Signature: ______________________________"


_DOCUMENT_LABELS = {
    "en": {"seller": "Seller", "address": "Address", "rin": "Registration no. (RIN)", "branch": "Branch code",
           "phone": "Phone", "to": "Supplier", "supplier_address": "Supplier address",
           "supplier_phone": "Supplier phone", "supplier_tax": "Supplier tax number",
           "supplier_contact": "Supplier contact"},
    "ar": {"seller": "البائع", "address": "العنوان", "rin": "رقم التسجيل الضريبي (RIN)", "branch": "كود الفرع",
           "phone": "التليفون", "to": "إلى", "supplier_address": "عنوان المورد",
           "supplier_phone": "تليفون المورد", "supplier_tax": "الرقم الضريبي للمورد",
           "supplier_contact": "مسؤول التواصل"},
}


def _branch_code_text(value) -> str:
    """The branch code as printed: a real code, or nothing. Zero is the unset default and is not printed."""
    code = str(value or "").strip()
    return "" if code in ("", "0") else code


def pharmacy_identity(settings: dict, branch=None, lang: str = "en", eta_cfg=None) -> List[tuple]:
    """The pharmacy's own identity block: the single source for every document that leaves the building.

    A purchase order, a credit note and a customer statement all print this block, so the pharmacy's name, address,
    registration number, branch code and phone cannot say five different things on five documents. One implementation
    in one place, and the documents call it; a second copy is how the three drifted apart in the first place.

    The labels are the ones the printed e-receipt uses for the same facts, and the address is built from the same ETA
    config the receipt and the e-invoice are built from, so a credit note cannot name the same registration number
    differently from a receipt. The phone is added here because a receipt does not print it. A blank value is left
    out rather than printed as an empty field, exactly as on the receipt.
    """
    labels = _DOCUMENT_LABELS["ar" if lang == "ar" else "en"]
    # The ETA config arrives from the caller: shared/ may not import app.modules at all, not even inside a function
    # (tests/test_architecture_layout.py reads every import, local ones included). Modules call
    # einvoice_config.load_config_or_none and hand the result in.
    cfg = eta_cfg
    # the document's own language picks the name: an English credit note to a supplier does not open with the Arabic
    # trade name (the receipt is Arabic-first because the customer is standing at the counter)
    name = ((settings.get("pharmacy_name_ar") or "") if lang == "ar"
            else (settings.get("pharmacy_name_en") or settings.get("pharmacy_name_ar") or "")).strip()
    address = ""
    if cfg is not None:
        parts = [cfg.street, cfg.building_number, cfg.region_city, cfg.governorate]
        if (cfg.postal_code or "").strip():
            parts.append(cfg.postal_code)
        address = ", ".join(str(p).strip() for p in parts if str(p or "").strip())
    # the phone follows the same per-branch override the address does (phone_<branch id>, then the pharmacy's own
    # number, then the branch's line): a supplier chasing a delivery calls the branch that placed the order
    branch_id = getattr(branch, "id", None)
    phone = (settings.get(f"phone_{branch_id}") or "").strip() if branch_id is not None else ""
    phone = phone or (settings.get("phone") or "").strip() or (getattr(branch, "phone", "") or "").strip()
    rows = [
        (labels["seller"], name),
        (labels["address"], address or (settings.get("pharmacy_address") or "").strip()),
        (labels["rin"], (cfg.rin if cfg else "") or ""),
        # "0" is the column's default, not a branch code: a document going to a supplier with "Branch code: 0" on it
        # reads as an unfinished form, so a zero is left out like any other blank value.
        (labels["branch"], _branch_code_text(getattr(branch, "eta_branch_code", "") or (cfg.branch_code if cfg else ""))),
        (labels["phone"], phone),
    ]
    return [(label, value) for label, value in rows if str(value or "").strip()]


def _report_identity_blocks(identity: List, lang: str, base_font: str, bold_font: str, align,
                            use_font: bool) -> List:
    """The letterhead above the lines, in the shape the e-receipt uses for its identity block.

    A ("", "") row starts a new group: the issuer above the hairline, the party the paper is addressed to below it.
    One table per group, so a supplier's tax number cannot be read as the pharmacy's (#1829)."""
    style = ParagraphStyle("ridv", fontName=base_font, fontSize=8.2, leading=10.4, alignment=align)
    label_style = ParagraphStyle("ridl", parent=style, fontName=bold_font)
    rtl = lang == "ar"

    def table_for(rows: List) -> Table:
        body = []
        for label, value in rows:
            label_cell = _identity_paragraph(label, label_style, use_font)
            value_cell = _identity_paragraph(value, style, use_font)
            body.append([value_cell, label_cell] if rtl else [label_cell, value_cell])
        # 140pt for the label column: "رقم التسجيل الضريبي (RIN)" wraps at 108 and leaves the number on a line of
        # its own, which reads as a value without a label
        table = Table(body, colWidths=[392, 140] if rtl else [140, 392])
        table.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 1),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ]))
        return table

    groups, current = [], []
    for label, value in identity:
        if not str(label or "").strip() and not str(value or "").strip():
            if current:
                groups.append(current)
            current = []
            continue
        current.append((label, value))
    if current:
        groups.append(current)
    out: List = []
    for i, rows in enumerate(groups):
        if i:
            # the hairline reads faster than a gap, and marks where the buyer's block ends
            out.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#94a3b8"),
                                  spaceBefore=5, spaceAfter=5))
        out.append(table_for(rows))
    return out


def build_pdf_report(title: str, subtitle: str, headers: List[str], rows: List[List[str]], lang: str = "en",
                     extra: Optional[List] = None, identity: Optional[List] = None,
                     period: Optional[tuple] = None, signature: Optional[List[str]] = None,
                     party_after_identity: bool = False) -> bytes:
    """A report page, with the letterhead and the signature a document that leaves the building needs.

    `identity` is (label, value) rows: who issues the paper, and - after an empty ("", "") row, which prints a
    hairline - the party it is addressed to, so a supplier's tax number never reads as the pharmacy's. `period`
    prints the span the paper covers. `signature` is the lines it has to come back with; a document that passes an
    identity and no signature gets the one default line. An internal sheet (a closing, an analytics export) passes
    none of them and reads exactly as before.

    `party_after_identity` puts the subtitle and the period below the identity instead of above it. A statement
    opens with who issued it and then names the customer it is for; an order opens with its own dates and then the
    letterhead. The issuer is never printed under the party the paper is addressed to.
    """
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

    id_style = ParagraphStyle("i", parent=cell_style, fontSize=9, leading=12)
    elements = [
        Paragraph(f"<b>{fmt(title)}</b>", title_style) if (not use_font and not rtl) else para(title, title_style),
    ]

    def party_lines() -> None:
        elements.append(para(subtitle, sub_style))
        period_text = report_period_text(period, lang)
        if period_text:
            elements.append(para(period_text, sub_style))

    if not party_after_identity:
        party_lines()
    if identity:
        # The buyer of a purchase order and the supplier of a credit note both need to know who issued the paper,
        # and an inspector needs it on anything that leaves the building (P2: no report carried the identity).
        elements.append(Spacer(1, 8))
        elements.extend(_report_identity_blocks(identity, lang, base_font, bold_font, align, use_font))
    if party_after_identity:
        elements.append(Spacer(1, 8))
        party_lines()
    elements.append(Spacer(1, 14))
    # Anything the caller wants above the table and below the identity: a receipt's totals, a notice, a stamp.
    if extra:
        elements.extend(extra)
        elements.append(Spacer(1, 8))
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
    signature_lines = signature if signature is not None else ([report_signature_text(lang)] if identity else [])
    if signature_lines:
        sig_style = ParagraphStyle("sig", parent=sub_style, fontSize=9, leading=12, alignment=align)
        elements.append(Spacer(1, 26))
        for line in signature_lines:
            if str(line or "").strip():
                elements.append(para(line, sig_style))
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
    # the same words unit_qty uses: "box" has no "s", it has "boxes" (#1775)
    one, many = _UNIT_WORDS.get(sold, (sold, sold))
    word = one if q == 1 else many
    if sold == "strip":
        tps = int(getattr(it, "tablets_per_strip", 0) or 0)
        if tps:
            return f"{_qty_text(q)} {word} ({_qty_text(q * tps)} tablets)"
    return f"{_qty_text(q)} {word}"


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


# The paper's own words (#1828). English is what the market prints today and stays byte-identical; Arabic is the
# same table in the pharmacy's language, with print_format's digits, separators and dates.
_RECEIPT_LABELS = {
    "en": {
        "title": "{pharmacy} — Sales Receipt",
        "headers": ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"],
        "subtotal": "Subtotal", "discount": "Discount", "tax": "Tax", "total": "TOTAL",
        "wallet_fee": "Wallet fee", "insurer_share": "Insurer share", "customer_share": "Customer share",
        "customer_paid_change": "Customer paid / Change", "paid_change": "Paid / Change",
        "on_account": "On account", "collected": "Collected at the door", "to_collect": "To collect at the door",
        "refunded_cash": "Refunded in cash", "debt_cancelled": "Debt cancelled",
        "invoice": "Invoice", "date": "Date", "payment": "Payment", "status": "Status", "egp": "EGP",
    },
    "ar": {
        "title": "{pharmacy} — إيصال بيع",
        "headers": ["الصنف", "التشغيلة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"],
        "subtotal": "المجموع", "discount": "الخصم", "tax": "الضريبة", "total": "الإجمالي",
        "wallet_fee": "رسم المحفظة", "insurer_share": "حصة التأمين", "customer_share": "حصة العميل",
        "customer_paid_change": "دفع العميل / الباقي", "paid_change": "المدفوع / الباقي",
        "on_account": "على الحساب", "collected": "المحصّل عند التسليم", "to_collect": "المطلوب عند التسليم",
        "refunded_cash": "المرتجع نقدًا", "debt_cancelled": "دين ملغي",
        "invoice": "فاتورة", "date": "التاريخ", "payment": "الدفع", "status": "الحالة", "egp": "ج.م",
    },
}

# How a payment rail reads on Arabic paper. A method the table does not know prints as stored, never as a guess.
_AR_METHODS = {"cash": "نقدي", "card": "كارت", "instapay": "إنستاباي", "wallet": "محفظة",
               "credit": "آجل", "insurance": "تأمين"}
_AR_STATUS = {"completed": "مكتمل", "refunded": "مرتجع", "cancelled": "ملغي", "held": "معلّق",
              "pending": "قيد الانتظار"}
# plural first: "strips" must not be read as "strip" and left half translated
_AR_UNIT_PHRASES = (("tablets", "أقراص"), ("tablet", "قرص"), ("strips", "شرائط"), ("strip", "شريط"),
                    ("boxes", "علبة"), ("boxs", "علبة"), ("box", "علبة"))


def _paper_money(value, lang: str) -> str:
    """A money cell on the receipt: Arabic-Indic digits and the Arabic separators on Arabic paper, 68.00 otherwise."""
    return document_money(value, lang) if lang == "ar" else f"{value:.2f}"


def _paper_price(text: str, lang: str) -> str:
    """A unit price that can carry four decimals (a tablet share of a box): the digits change, the precision does not."""
    return document_digits(str(text), lang).replace(".", "\u066b") if lang == "ar" else str(text)


def _paper_qty(it, lang: str) -> str:
    """The count and its unit in the paper's language, with the tablet count beside a strip exactly as in English."""
    text = sold_unit_qty(it)
    if lang != "ar":
        return text
    for word, arabic in _AR_UNIT_PHRASES:
        text = re.sub(rf"\b{word}\b", arabic, text)
    return document_digits(text, lang)


def sale_payment_label(sale, lang: str = "en") -> str:
    """How the bill was paid, in the paper's language: every rail of a split tender, not only the largest."""
    label = payment_label(sale)
    if lang != "ar":
        return label
    return " + ".join(_AR_METHODS.get(part.strip().lower(), part.strip()) for part in label.split("+"))


def _sale_receipt_rows(sale, lang: str = "en") -> List[List[str]]:
    """The receipt's table rows (the PDF builder and the tests share them). English is the default and unchanged."""
    L = _RECEIPT_LABELS[lang]
    rows = [
        [
            # an exempt line says so on its own row: on a mixed bill the customer has to be able to see which item
            # carried the VAT and which did not (the totals below only show the invoice's tax). The name is the
            # paper's language (#1828); the marker follows it rather than printing a Latin word on Arabic paper.
            (
                (it.medicine_name_ar or it.medicine_name_en) if lang == "ar" else it.medicine_name_en
            ) + ((" (معفى)" if lang == "ar" else " (exempt)") if getattr(it, "tax_treatment", None) == "exempt" else ""),
            it.batch_number or "-",
            _paper_qty(it, lang),
            _paper_price(sold_unit_price_text(it), lang),
            _paper_money(it.line_total, lang),
        ]
        for it in sale.items
    ]
    rows.append(["", "", "", L["subtotal"], _paper_money(sale.subtotal, lang)])
    if sale.discount_amount > 0:
        rows.append(["", "", "", L["discount"], f"-{_paper_money(sale.discount_amount, lang)}"])
    if sale.tax_amount > 0:
        rows.append(["", "", "", L["tax"], _paper_money(sale.tax_amount, lang)])
    rows.append(["", "", "", L["total"], f"{_paper_money(sale.total_amount, lang)} {L['egp']}"])
    wallet_fee = D(getattr(sale, "wallet_fee", 0) or 0)
    if wallet_fee > 0:
        # a wallet payment carries the provider's fee on top of the bill (settings wallet_fee_pct): without its own
        # line the receipt shows the customer handing over more than the total with nothing explaining the extra
        rows.append(["", "", "", L["wallet_fee"], _paper_money(wallet_fee, lang)])
    claim = getattr(sale, "claim", None)
    if claim is not None:
        if claim.company:
            company = (claim.company.name_ar or claim.company.name_en) if lang == "ar" else claim.company.name_en
        else:
            company = ""
        pct = document_digits(f"{claim.coverage_pct:.0f}", lang)
        insurer = (f"{L['insurer_share']} ({company}, {pct}٪)" if lang == "ar"
                   else f"{L['insurer_share']} ({company}, {pct}%)")
        rows.append(["", "", "", insurer, _paper_money(claim.company_share, lang)])
        rows.append(["", "", "", L["customer_share"], _paper_money(claim.customer_share, lang)])
        rows.append(["", "", "", L["customer_paid_change"],
                     f"{_paper_money(sale.amount_paid - claim.company_share, lang)} / "
                     f"{_paper_money(sale.change_amount, lang)}"])
    else:
        rows.append(["", "", "", L["paid_change"],
                     f"{_paper_money(sale.amount_paid, lang)} / {_paper_money(sale.change_amount, lang)}"])
    # a bill paid across two rails names each one and its amount: with only the total, the whole bill reads as the
    # rail the sale is stored under (its largest leg) and the customer's card payment appears nowhere
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        for method, amount in legs:
            label = _AR_METHODS.get(method, method) if lang == "ar" else method.capitalize()
            rows.append(["", "", "", label, _paper_money(amount, lang)])
    if claim is None and sale.payment_method == "credit":
        # a credit sale leaves part of the bill on the customer's account: the receipt says how much, instead of
        # leaving him to subtract what he paid from the total
        owed = max(Decimal("0"), D(sale.total_amount) - (D(sale.amount_paid) - D(sale.change_amount or 0)))
        if owed > 0:
            rows.append(["", "", "", L["on_account"], _paper_money(owed, lang)])
    if getattr(sale, "cash_at_door", False) and (sale.delivery_status or "") not in ("failed", "cancelled"):
        # the driver collects this invoice at the door: the paper has to say how much he must bring back, and once
        # it is delivered, what he actually collected and the shortfall the customer now owes
        total = D(sale.total_amount)
        collected = max(Decimal("0"), D(sale.delivery_collected or 0))
        if sale.delivery_status == "delivered":
            rows.append(["", "", "", L["collected"], _paper_money(collected, lang)])
            if total - collected > 0 and sale.payment_method != "credit":  # a credit sale already shows its debt above
                rows.append(["", "", "", L["on_account"], _paper_money(total - collected, lang)])
        else:
            rows.append(["", "", "", L["to_collect"], _paper_money(max(Decimal("0"), total - collected), lang)])
    if sale.status == "refunded" and getattr(sale, "refund_debt_cancelled", None) is not None:
        # a paid-then-refunded customer gets his money back; only the still-unpaid remainder cancelled debt,
        # and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(sale.refund_debt_cancelled)
        rows.append(["", "", "", L["refunded_cash"], _paper_money(D(sale.total_amount) - cancelled, lang)])
        if cancelled > 0:
            rows.append(["", "", "", L["debt_cancelled"], _paper_money(cancelled, lang)])
    return rows


def sale_receipt_document(sale, settings: dict[str, str], lang: str = "en") -> dict:
    """The sale receipt as a document: title, subtitle, table headers and rows, in one language (#1828).

    One model, so the printed page, the paper's tests and the till's own copy cannot describe the same sale in two
    different languages or with two different figures.
    """
    lang = "ar" if str(lang or "").strip().lower() == "ar" else "en"
    L = _RECEIPT_LABELS[lang]
    pharmacy = ((settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en")) if lang == "ar"
                else settings.get("pharmacy_name_en")) or "PharmaCore Pharmacy"
    status = (sale.status or "").strip()
    status_label = _AR_STATUS.get(status.lower(), status.upper()) if lang == "ar" else status.upper()
    subtitle = " | ".join([
        f"{L['invoice']}: {sale.invoice_number}",
        f"{L['date']}: {document_datetime(sale.created_at, lang)}",
        f"{L['payment']}: {sale_payment_label(sale, lang)}",
        f"{L['status']}: {status_label}",
    ])
    return {"lang": lang, "title": L["title"].format(pharmacy=pharmacy), "subtitle": subtitle,
            "headers": list(L["headers"]), "rows": _sale_receipt_rows(sale, lang)}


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


def _return_receipt_rows(ret) -> List[List[str]]:
    """The return receipt's table rows (the PDF builder and the tests share them)."""
    rows = [
        [
            i.medicine.name_en if i.medicine else "",
            return_batch_number(i),
            i.unit or "box",
            str(i.quantity),
            refund_unit_price_text(i.amount, i.quantity),
            f"{i.amount:.2f}",
        ]
        for i in ret.items
    ]
    refund = D(ret.refund_amount)
    sale = getattr(ret, "sale", None)
    # the VAT inside the refund, on its own line: the returned lines' own tax, the figure the ledger reverses
    # (values.refund_tax). An exempt line hands back none, and a sale from before the per-line columns keeps the
    # pro-rated rule inside the same function, so the paper and the books cannot disagree.
    refund_tax = refund_tax_of(ret, sale)
    if refund_tax > 0:
        rows.append(["", "", "", "", "Net", f"{refund - refund_tax:.2f}"])
        rows.append(["", "", "", "", "VAT", f"{refund_tax:.2f}"])
    rows.append(["", "", "", "", "Refund total", f"{refund:.2f} EGP"])
    if getattr(ret, "company_part", None) and D(ret.company_part) > 0:
        rows.append(["", "", "", "", "Insurer share", f"{D(ret.company_part):.2f}"])
    if getattr(ret, "debt_part", None) is not None:
        # paid-then-returned: the customer gets back what he actually paid; only the still-unpaid remainder
        # cancelled debt, and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(ret.debt_part)
        rows.append(["", "", "", "", "Refunded in cash", f"{D(ret.refund_amount) - D(ret.company_part or 0) - cancelled:.2f}"])
        if cancelled > 0:
            rows.append(["", "", "", "", "Debt cancelled", f"{cancelled:.2f}"])
    return rows


def build_return_receipt_pdf(ret, settings: dict[str, str], eta: Optional[dict[str, str]] = None) -> bytes:
    pharmacy_name = settings.get("pharmacy_name_en", "PharmaCore Pharmacy")
    headers = ["Medicine", "Batch", "Unit", "Qty", "Price (EGP)", "Amount (EGP)"]
    rows = _return_receipt_rows(ret)
    invoice = ret.sale.invoice_number if ret.sale else ""
    subtitle = (
        f"Return: RET-{ret.id:05d} | Invoice: {invoice} | Date: {ret.created_at.strftime('%Y-%m-%d %H:%M')} | "
        f"Refund: {_refund_label(ret)}"
    )
    fonts = _register_fonts()
    extra = _eta_block(eta, "PCSans" if fonts else "Helvetica", "PCSans-Bold" if fonts else "Helvetica-Bold",
                       TA_LEFT, fonts) if eta else []
    return build_pdf_report(f"{pharmacy_name} — Return Receipt", subtitle, headers, rows, extra=extra)


def payment_label(sale) -> str:
    """How the bill was paid, on the receipt's header line: every rail of a split tender, not only the largest."""
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        return " + ".join(method.upper() for method, _ in legs)
    return (sale.payment_method or "cash").upper()


def receipt_eta_notice(eta: dict[str, str]) -> tuple[str, str]:
    """(English, Arabic) line for a paper that is not a submitted e-receipt; ("", "") when it is one.

    The three states are told apart on the paper itself (#1780): switched off is a different paper from not
    configured, and both are different from a receipt that is simply not submitted yet.
    """
    state = str(eta.get("state", "") or "").strip().lower()
    if state in ("", "ok"):
        return ("", "")
    detail = str(eta.get("state_detail", "") or "").strip()
    if state == "disabled":
        return ("E-invoice: switched off in settings. This paper is NOT an e-receipt.",
                "الإيصال الإلكتروني مقفول من الإعدادات. الورقة دي مش فاتورة إلكترونية.")
    if state == "queued":
        # the paper names the way out for the customer: the number on it is the invoice number, and the QR can be asked
        # for once the receipt has actually been sent (#1837)
        return ("E-invoice: not sent to the tax authority yet. It will be sent - ask for a reprint and the QR will be "
                "on it.",
                "الإيصال الإلكتروني لسه ما اتبعتش للمصلحة — هيتبعت، وتقدر تطلبه مطبوع تاني بالـQR بعد كده.")
    if state == "blocked":
        # the reason is a server string, often English: it prints on its own line (receipt_eta_detail) instead of
        # being spliced into the Arabic sentence, the same way the missing-settings line does (#1780)
        return ("E-invoice: NOT sent. The reason is printed below - fix it and reprint.",
                "الإيصال الإلكتروني ما اتبعتش. السبب مطبوع تحت — صلّحه واطبع الورقة تاني.")
    if state == "missing":
        # The setting's own name stays out of the Arabic sentence: a Latin key inside RTL text breaks the line's
        # direction and makes a paper an inspector reads look sloppy. It prints on its own line below
        # (receipt_eta_detail) where it reads left to right as the key it is.
        return ("E-invoice: submission is stopped, the settings are incomplete. This paper is NOT an e-receipt.",
                "الإرسال للضريبة متوقف — الإعدادات ناقصة. الورقة دي مش فاتورة إلكترونية.")
    return ("E-invoice: not submitted yet.", "الإيصال الإلكتروني لسه ما اتبعتش.")


def receipt_eta_detail(eta: dict[str, str]) -> str:
    """The Latin line under the notice: which settings are missing, in the names the settings screen uses.

    It is kept apart from the sentence so it prints as one left-to-right line on an 80mm slip as well as on the
    A4 page, instead of being spliced into the middle of an Arabic sentence (#1780).
    """
    state = str(eta.get("state", "") or "").strip().lower()
    detail = str(eta.get("state_detail", "") or "").strip()
    if state == "blocked":
        return f"Reason: {detail}" if detail else "Reason: not recorded"
    if state != "missing":
        return ""
    return f"Missing: {detail}" if detail else "Missing: settings"


_IDENTITY_LABELS = {
    "en": {"seller": "Seller", "address": "Address", "rin": "Registration no. (RIN)", "branch": "Branch code",
           "pos": "POS serial", "buyer": "Buyer", "buyer_id": "Buyer ID", "payment": "Payment method",
           "reference": "Reference", "uuid": "E-receipt UUID", "not_submitted": ("E-invoice", "not submitted")},
    "ar": {"seller": "البائع", "address": "العنوان", "rin": "رقم التسجيل الضريبي (RIN)", "branch": "كود الفرع",
           "pos": "سيريال الكاشير", "buyer": "العميل", "buyer_id": "رقم العميل", "payment": "طريقة الدفع",
           "reference": "المرجع", "uuid": "رقم الإيصال الإلكتروني", "not_submitted": ("الإيصال الإلكتروني", "لسه ما اتبعتش")},
}


def _payment_label(raw: str, lang: str) -> str:
    """The payment method as the paper's own language names it (#1828).

    The block printed the raw column value, so an Arabic receipt told the customer "Payment method: CASH" - the till's
    word, in the till's alphabet, on a paper written in his. English keeps the value the document carries.
    """
    text = str(raw or "").strip()
    if not text or lang != "ar":
        return text
    return " + ".join(_AR_METHODS.get(part.strip().lower(), part.strip()) for part in text.split("+"))


def receipt_identity_rows(eta: dict[str, str], lang: str = "en") -> List[tuple[str, str]]:
    """The lines a legal e-receipt carries besides its items (Law 206/2020 art. 37, Executive Regulations art. 42).

    An empty value is left out rather than printed as a blank field: a page that says "Registration no. (RIN):" with
    nothing after it looks complete and is not, so the missing piece stays visibly missing.
    """
    # The seller's own identity is not conditional on the e-invoice having been sent: the tax registration number, the
    # branch code and the till's serial are facts of the pharmacy whatever the submission state is. A paper that hides
    # them because ETA is switched off leaves the customer holding a receipt with no issuer on it (P1 on the paper).
    L = _IDENTITY_LABELS["ar" if str(lang or "").strip().lower() == "ar" else "en"]
    rows = [
        (L["seller"], eta.get("seller_name", "")),
        (L["address"], eta.get("seller_address", "")),
        (L["rin"], eta.get("rin", "")),
        # "0" is the column's default, not a branch code: a receipt that says "Branch code: 0" reads as an unfinished
        # form in the customer's hand, the same rule the statement and the purchase order follow (#1829)
        (L["branch"], _branch_code_text(eta.get("branch_code", ""))),
        (L["pos"], eta.get("pos_serial", "")),
        (L["buyer"], eta.get("buyer_name", "")),
        (L["buyer_id"], eta.get("buyer_id", "")),
        (L["payment"], _payment_label(eta.get("payment", ""), lang)),
        (L["reference"], eta.get("reference", "")),
        (L["uuid"], eta.get("uuid", "")),
    ]
    out = [(label, str(value).strip()) for label, value in rows if str(value or "").strip()]
    if not str(eta.get("uuid", "") or "").strip():
        out.append(L["not_submitted"])
    return out


# What the code under the QR is called, in the paper's two languages. One source: the till's slip, the return voucher
# and the A4 PDF all print these exact words (#1826/#1827), so a customer cannot be handed two names for one code.
RECEIPT_QR_CAPTION = {"ar": "إيصال إلكتروني — مصلحة الضرائب", "en": "E-invoice — ETA"}


def receipt_qr_caption(lang: str = "en") -> str:
    """The caption under the QR in the paper's language."""
    return RECEIPT_QR_CAPTION["ar" if str(lang or "").strip().lower() == "ar" else "en"]


def receipt_qr_drawing(qr: str, size: float = 92.0) -> Optional[Drawing]:
    """The ETA receipt QR: the portal link the SDK defines, drawn at `size` points square."""
    if not (qr or "").strip():
        return None
    widget = QrCodeWidget(qr)
    x1, y1, x2, y2 = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(widget)
    return drawing


def _identity_paragraph(text: str, style, use_font: bool):
    """An identity line, shaped like every other cell: an Arabic pharmacy name must not print reversed."""
    value = str(text)
    if use_font and re.search(r"[\u0600-\u06FF]", value):
        return RtlParagraph(value, style, _escape)
    return Paragraph(_escape(value), style)


def receipt_eta_notice_lines(eta: dict[str, str], lang: str = "en") -> List[str]:
    """The notice's lines in the order the paper prints them: the paper's own language comes first (#1828).

    An Arabic receipt that opens its warning in English makes the customer read a sentence he may not read at all
    before the one written for him.
    """
    en, ar = receipt_eta_notice(eta)
    if not en:
        return []
    if str(lang or "").strip().lower() == "ar" and ar:
        return [ar, en]
    return [en] + ([ar] if ar else [])


def _eta_notice_box(notice: tuple[str, str], base_font: str, bold_font: str, align, use_font: bool = False,
                    notice_eta: Optional[dict[str, str]] = None, lang: str = "en") -> List:
    """A boxed warning in place of the identity block: the difference from an e-receipt shows in the shape.

    The paper's own language comes first: an Arabic receipt that opens its warning in English makes the customer read
    a sentence he may not read at all before the one written for him (#1828).
    """
    style = ParagraphStyle("etan", fontName=bold_font, fontSize=8.4, leading=10.6, alignment=align)
    ar_style = ParagraphStyle("etana", parent=style)
    ordered = receipt_eta_notice_lines(notice_eta if notice_eta is not None else {}, lang) or [notice[0]]
    lines = []
    for text in ordered:
        style_for = ar_style if text == notice[1] and notice[1] else style
        lines.append(_identity_paragraph(text, style_for, use_font))
    detail = receipt_eta_detail(notice_eta) if notice_eta is not None else ""
    if detail:
        detail_style = ParagraphStyle("etand", fontName=base_font, fontSize=7.4, leading=9.4, alignment=0)
        lines.append(_identity_paragraph(detail, detail_style, use_font))
    box = Table([[lines]], colWidths=[532])
    box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.1, colors.HexColor("#B91C1C")),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FEF2F2")),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return [box]


def _eta_block(eta: dict[str, str], base_font: str, bold_font: str, align, use_font: bool = False,
               lang: str = "en") -> List:
    """Identity table plus the QR, above the item table on a receipt - or a boxed notice when it is not an e-receipt."""
    notice = receipt_eta_notice(eta)
    # The notice says what the paper is not; the identity says who issued it. Both belong on the page: a boxed warning
    # is not a replacement for the pharmacy's registration number and the till's serial (P1 on the paper).
    blocks: List = []
    if notice[0]:
        blocks.extend(_eta_notice_box(notice, base_font, bold_font, align, use_font, eta, lang))
    rows = receipt_identity_rows(eta, lang)
    qr = receipt_qr_drawing(eta.get("qr", ""))
    if not rows and qr is None:
        return blocks
    style = ParagraphStyle("etav", fontName=base_font, fontSize=7.6, leading=9.8, alignment=align)
    label_style = ParagraphStyle("etal", parent=style, fontName=bold_font)
    # The label sits on the right and its value to its left on an Arabic paper, the same way the statement prints the
    # same block (#1829): a mirrored block is what RTL means, and the value column is the wide one so the value ends
    # beside its label instead of being flung to the far edge of the page.
    rtl = lang == "ar"
    body = []
    for label, value in rows:
        label_cell = _identity_paragraph(label, label_style, use_font)
        value_cell = _identity_paragraph(value, style, use_font)
        body.append([value_cell, label_cell] if rtl else [label_cell, value_cell])
    # 132pt for the Arabic label column, the width the statement gives it: "رقم التسجيل الضريبي (RIN)" wraps below
    # that and leaves the number on a line of its own, which reads as a value without a label (#1829 measured it)
    identity = Table(body, colWidths=[296, 132] if rtl else [104, 324])
    identity.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]))
    if qr is not None:
        # the code prints with its own name, the same words the till's slip prints under it
        cap_style = ParagraphStyle("etac", fontName=base_font, fontSize=7.2, leading=9, alignment=TA_CENTER)
        qr = [qr, _identity_paragraph(receipt_qr_caption(lang), cap_style, use_font)]
    cells = [[identity, qr]] if qr is not None else [[identity]]
    outer = Table(cells, colWidths=[428, 104] if qr is not None else [532])
    outer.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    blocks.append(outer)
    return blocks


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str], eta: Optional[dict[str, str]] = None,
                           lang: str = "en") -> bytes:
    """The sale receipt PDF in the paper's language: the language is a parameter, not the build's own default (#1828)."""
    document = sale_receipt_document(sale, settings, lang)
    fonts = _register_fonts()
    extra = _eta_block(eta, "PCSans" if fonts else "Helvetica", "PCSans-Bold" if fonts else "Helvetica-Bold",
                       TA_RIGHT if document["lang"] == "ar" else TA_LEFT, fonts,
                       lang=document["lang"]) if eta else []
    return build_pdf_report(document["title"], document["subtitle"], document["headers"], document["rows"],
                            lang=document["lang"], extra=extra)
