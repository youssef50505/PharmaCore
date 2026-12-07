"""PDF output: the RTL text shaper, the report table builder, and the sale and return receipts.
Moved out of shared/services.py so the ORM helpers and the PDF stack do not share a module; services.py
re-exports every name here, so existing imports keep working."""
import io
import logging
import re
import sys
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import List, Mapping, Optional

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
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import Sale
from app.shared.values import D, money_round, refund_tax as refund_tax_of


def _resolve_font_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "app" / "shared" / "fonts"
    return Path(__file__).resolve().parent / "fonts"


_FONT_DIR = _resolve_font_dir()
_FONT_READY: Optional[bool] = None
_AR_READY: Optional[bool] = None
# Faces whose ToUnicode map fell back to the subset order, so the warning is said once per face.
_CMAP_FALLBACKS: List[str] = []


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


def _register_arabic_fonts() -> bool:
    """Register the Arabic-capable family (Amiri, OFL: Arabic and Latin in one file).

    DejaVuSans, the Latin family above, carries no Arabic glyph at all, so an Arabic slip printed with it came out
    with the letters missing whatever the string said: the font was the defect, not the translation (#1497)."""
    global _AR_READY
    if _AR_READY is None:
        font_dir = _resolve_font_dir() if (getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")) else _FONT_DIR
        try:
            pdfmetrics.registerFont(TTFont("PCAr", str(font_dir / "Amiri-Regular.ttf")))
            pdfmetrics.registerFont(TTFont("PCAr-Bold", str(font_dir / "Amiri-Bold.ttf")))
            pdfmetrics.registerFontFamily("PCAr", normal="PCAr", bold="PCAr-Bold")
            _install_logical_tounicode()  # the new faces need the same logical map, or the text comes back shaped
            _AR_READY = True
        except Exception:
            _AR_READY = False
    return _AR_READY


def _install_logical_tounicode() -> None:
    """Point the PDF's ToUnicode map at the letters, not at the shaped forms reportlab is handed.

    The shaper hands reportlab Arabic Presentation Forms-B (U+FE70..U+FEFF) and the lam-alef ligatures. reportlab
    writes its ToUnicode CMap straight from those codes, so anything that reads the text back out of the PDF - a
    copy from the receipt, a screen reader, or a test that extracts the page - gets U+FEFB and friends instead of
    "لا", and plain Arabic never appears. NFKC takes every presentation form back to the letters it stands for, so
    the CMap points at the logical characters. The glyphs on the page are untouched: this only changes the map from
    the drawn code back to text.

    The map is built from the font's own `cmap` table, not from the order reportlab hands us its subset in: that
    order is reportlab's business and it moves between versions and interpreters, and a map built on it came out
    shifted on the CI runner (python 3.12, reportlab 5.1.3) while it read correctly locally (3.10, 5.1.0)."""
    if getattr(ttfonts, "_pc_logical_tounicode", False):
        return
    def _utf16(text: str) -> str:
        return text.encode("utf-16-be").hex().upper()

    face_maps: dict = {}
    registered_names = ("PCSans", "PCSans-Bold", "PCAr", "PCAr-Bold")

    def _maps_for_face(face_name: str):
        """(character -> glyph id, glyph id -> character) as the font file itself declares them.

        reportlab hands the CMap builder the face name it embedded (`AAAAAA+Amiri-Regular`), not the name the font
        was registered under, so the registered names are searched for the face that matches."""
        if face_name not in face_maps:
            face_maps[face_name] = None
            for registered in registered_names:
                try:
                    name = pdfmetrics.getFont(registered).face.name
                except Exception:
                    continue
                if (name.decode() if isinstance(name, bytes) else name) != face_name:
                    continue
                char_to_glyph = dict(getattr(pdfmetrics.getFont(registered).face, "charToGlyph", {}) or {})
                glyph_to_char: dict = {}
                for code, glyph in char_to_glyph.items():
                    # the lowest code wins where two share a glyph, so the map is the same whatever order it is in
                    if glyph not in glyph_to_char or code < glyph_to_char[glyph]:
                        glyph_to_char[glyph] = code
                face_maps[face_name] = (char_to_glyph, glyph_to_char)
                break
        return face_maps[face_name]

    def _logical(char: str) -> str:
        """The characters a glyph stands for, in the order the page draws them.

        The text this map is built from is already in visual order: the shaper hands reportlab the presentation
        forms, right to left. A lam-alef ligature stands for two letters, so it has to hand them over in that same
        visual order. Written the other way round, a reader that reverses the run - pdftotext does - prints the two
        letters swapped and the word loses a letter (الإيصال came back as اإليصال). Latin ligatures keep their
        order, because Latin runs are not reversed.
        """
        text = unicodedata.normalize("NFKC", char)
        if len(text) > 1 and all("\u0600" <= c <= "\u06FF" for c in text):
            return text[::-1]
        return text

    def make(fontname: str, subset) -> str:
        maps = _maps_for_face(fontname.split("+")[-1])
        if maps is None:
            # No registered face matches the name reportlab embedded. Do not ship an empty map: fall back to exactly
            # what this function did before it read the font's own cmap, the subset in reportlab's order with NFKC
            # applied. That is main's behaviour byte for byte, so a face whose name changes prints and extracts the
            # same paper it always did, and the warning names it once so the gap is visible instead of silent.
            if fontname not in _CMAP_FALLBACKS:
                _CMAP_FALLBACKS.append(fontname)
                logging.getLogger(__name__).warning(
                    "ToUnicode: no registered face matches %s, using the subset order", fontname)
            pairs = [(i, _logical(chr(int(v)))) for i, v in enumerate(subset)]
        else:
            char_to_glyph, glyph_to_char = maps
            pairs = []
            for code, value in enumerate(subset):
                value = int(value)
                char = chr(value) if value in char_to_glyph else (
                    chr(glyph_to_char[value]) if value in glyph_to_char else None)
                if char is None:
                    continue  # a glyph that stands for no character: leave it out, never a NUL
                pairs.append((code, _logical(char)))
            if not pairs:
                pairs = [(i, _logical(chr(int(v)))) for i, v in enumerate(subset)]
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


_FIGURE_CELL = re.compile(r"^\s*[+-]?[0-9\u0660-\u0669][0-9\u0660-\u0669.,\u066c\u066b]*\s*"
                          r"(?:%|[A-Za-z]{1,8}|[\u0600-\u06FF][\u0600-\u06FF.\s]{0,5})?\s*$")


def _is_figure_cell(cell) -> bool:
    """A cell that is a figure with at most a short unit after it: "3", "204.00", "1 box", "312.00 EGP".

    Looser than `_is_figure`, which also decides the larger type: here the question is only whether a column is read
    against the end of the line, and a unit word does not stop it being a column of figures. A compound cell
    ("100000.00 / 99688.00") is not one, and neither is a date.
    """
    return bool(_FIGURE_CELL.match(str(cell)))


def _numeric_columns(headers, rows) -> List[bool]:
    """Which columns carry figures: most of the filled cells in the column are figures, and there is at least one.

    Most, not all: a totals row prints its figure with the currency ("313.20 EGP") and a paid/change row prints two
    figures in one cell, and neither should drop a money column out of alignment.
    """
    flags = []
    for i in range(len(headers)):
        cells = [r[i] for r in rows if i < len(r) and str(r[i]).strip()]
        figures = sum(1 for c in cells if _is_figure_cell(c))
        flags.append(figures > 0 and figures * 2 > len(cells))
    return flags


def build_pdf_report(title: str, subtitle: str, headers: List[str], rows: List[List[str]], lang: str = "en",
                     extra: Optional[List] = None, arabic_face: bool = False,
                     after: Optional[List] = None) -> bytes:
    latin_font = _register_fonts()
    # Only a paper that asks for it is set in the Arabic face. The reports keep the face they always used, so this
    # change cannot move a byte of a report PDF (test_report_exports pins DejaVuSans there).
    ar_font = arabic_face and lang == "ar" and _register_arabic_fonts()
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
    # A receipt carries identity above its lines; a report passes nothing here and is unchanged.
    if extra:
        elements.extend(extra)
        elements.append(Spacer(1, 8))
    # A column of figures is read against the end of the line, so its header is set from that same end. A header set
    # from the other end stops short of its numbers, and the empty band it leaves at the edge of the table reads as a
    # column with nothing in it.
    end = TA_LEFT if rtl else TA_RIGHT
    numeric = _numeric_columns(headers, rows)
    head_styles = [ParagraphStyle(f"h{i}", parent=head_style, alignment=end) if numeric[i] else head_style
                   for i in range(len(headers))]
    num_end = ParagraphStyle("ne", parent=num_style, alignment=end)
    cell_end = ParagraphStyle("ce", parent=cell_style, alignment=end)
    head = [para(h, head_styles[i]) for i, h in enumerate(headers)]
    body = [[para(c, ((num_end if _is_figure(c) else cell_end) if (i < len(numeric) and numeric[i]) else
                      (num_style if _is_figure(c) else cell_style)))
             for i, c in enumerate(r)] for r in rows]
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
    # a note about the table as a whole, printed under it at full width: inside a cell it would wrap to three lines
    # beside a figure it does not belong to
    if after:
        elements.extend(after)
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


_RECEIPT_LABELS_AR = {
    "Subtotal": "الإجمالي الفرعي", "Discount": "الخصم", "Tax": "الضريبة", "TOTAL": "الإجمالي",
    "Wallet fee": "رسوم المحفظة", "Customer share": "على العميل", "Paid / Change": "المدفوع / الباقي",
    "On account": "على الحساب", "Collected at the door": "المحصّل عند الباب",
    "To collect at the door": "يُحصَّل عند الباب", "Refunded cash": "المرتجع نقدًا",
    "Debt cancelled": "دين ملغي",
}

# A paper that is Arabic has to be Arabic in its values too, not only in its labels: `CASH` and `COMPLETED` inside
# an Arabic line read as a half-translated paper. A value the map does not know stays as it was written.
_SALE_PAYMENT_AR = {"cash": "نقدي", "card": "بطاقة", "wallet": "محفظة", "credit": "آجل", "insurance": "تأمين"}
_SALE_STATUS_AR = {"completed": "مكتمل", "refunded": "مرتجع", "hold": "معلّق", "voided": "ملغي",
                   "pending": "معلّق", "cancelled": "ملغي"}
_UNIT_AR = {"box": "علبة", "boxes": "علبة", "pack": "علبة", "packs": "علبة", "strip": "شريط",
            "strips": "شريط", "bottle": "زجاجة", "bottles": "زجاجة", "tablet": "قرص", "tablets": "قرص",
            "tube": "أنبوب", "tubes": "أنبوب", "sachet": "كيس", "sachets": "كيس", "piece": "قطعة",
            "pieces": "قطعة"}


def _word_ar(value: str, table: dict) -> str:
    """The Arabic word for a stored value, or the value itself when the table does not know it."""
    return table.get(str(value or "").strip().lower(), value)


def _qty_ar(text: str) -> str:
    """`1 box` said in Arabic; a unit the map does not know is left exactly as it was written."""
    number, _, unit = str(text).partition(" ")
    return f"{number} {_UNIT_AR[unit.lower()]}" if unit.lower() in _UNIT_AR else str(text)


def _receipt_label(text: str, ar: bool) -> str:
    """A totals label in the paper's language. The item rows carry no label, so they are left alone."""
    if not ar:
        return text
    if text in _RECEIPT_LABELS_AR:
        return _RECEIPT_LABELS_AR[text]
    for english, arabic in (("Insurer share (", "حصة التأمين ("), ("Customer paid / Change", "المدفوع / الباقي")):
        if text.startswith(english):
            return arabic + text[len(english):]
    return text


def _sale_receipt_rows(sale, lang: str = "en") -> List[List[str]]:
    """The receipt's table rows (the PDF builder and the tests share them), in the caller's language."""
    ar = lang == "ar"

    def label(text: str) -> str:
        return _receipt_label(text, ar)

    def name(it) -> str:
        return (getattr(it, "medicine_name_ar", "") or it.medicine_name_en) if ar else it.medicine_name_en

    def marked(it) -> str:
        """The line says what it is, but only where that separates it from another line.

        On a bill that is all one kind, a mark on every line is the same word repeated as many times as there are items:
        that reads like a program's output, not a pharmacy document, and the bill-level statement says it once. On a
        mixed bill the mark is what explains why the tax line covers only part of the goods. `zero-rated` is a different
        statement from `exempt` on a return, so the paper names both. A shop-rate line stays unmarked either way.
        """
        if not mixed:
            return name(it)
        treatment = getattr(it, "tax_treatment", None) or "shop"
        if treatment == "exempt":
            return f"{name(it)} ({'معفى' if ar else 'exempt'})"
        if treatment == "zero":
            return f"{name(it)} ({'صفر٪' if ar else 'zero-rated'})"
        return name(it)

    treatments = {(getattr(it, "tax_treatment", None) or "shop") for it in sale.items}
    mixed = len(treatments) > 1

    rows = [
        [
            marked(it),
            it.batch_number or "-",
            sold_unit_qty(it) if not ar else _qty_ar(sold_unit_qty(it)),
            sold_unit_price_text(it),
            f"{it.line_total:.2f}",
        ]
        for it in sale.items
    ]
    rows.append(["", "", "", label("Subtotal"), f"{sale.subtotal:.2f}"])
    if sale.discount_amount > 0:
        rows.append(["", "", "", label("Discount"), f"-{sale.discount_amount:.2f}"])
    if sale.tax_amount > 0:
        rows.append(["", "", "", label("Tax"), f"{sale.tax_amount:.2f}"])
    rows.append(["", "", "", label("TOTAL"),
                 f"{sale.total_amount:.2f} {'ج.م' if ar else 'EGP'}"])
    wallet_fee = D(getattr(sale, "wallet_fee", 0) or 0)
    if wallet_fee > 0:
        # a wallet payment carries the provider's fee on top of the bill (settings wallet_fee_pct): without its own
        # line the receipt shows the customer handing over more than the total with nothing explaining the extra
        rows.append(["", "", "", label("Wallet fee"), f"{wallet_fee:.2f}"])
    claim = getattr(sale, "claim", None)
    if claim is not None:
        rows.append(["", "", "", label(f"Insurer share ({claim.company.name_en if claim.company else ''}, {claim.coverage_pct:.0f}%)"), f"{claim.company_share:.2f}"])
        rows.append(["", "", "", label("Customer share"), f"{claim.customer_share:.2f}"])
        if ar:
            # paid and change on separate rows: the label reads paid-then-change, and one cell holding two figures
            # reads the other way round once the line is laid out right to left
            rows.append(["", "", "", "المدفوع", f"{sale.amount_paid - claim.company_share:.2f}"])
            rows.append(["", "", "", "الباقي", f"{sale.change_amount:.2f}"])
        else:
            rows.append(["", "", "", label("Customer paid / Change"), f"{sale.amount_paid - claim.company_share:.2f} / {sale.change_amount:.2f}"])
    elif ar:
        rows.append(["", "", "", "المدفوع", f"{sale.amount_paid:.2f}"])
        rows.append(["", "", "", "الباقي", f"{sale.change_amount:.2f}"])
    else:
        rows.append(["", "", "", label("Paid / Change"), f"{sale.amount_paid:.2f} / {sale.change_amount:.2f}"])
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
            rows.append(["", "", "", label("On account"), f"{owed:.2f}"])
    if getattr(sale, "cash_at_door", False) and (sale.delivery_status or "") not in ("failed", "cancelled"):
        # the driver collects this invoice at the door: the paper has to say how much he must bring back, and once
        # it is delivered, what he actually collected and the shortfall the customer now owes
        total = D(sale.total_amount)
        collected = max(Decimal("0"), D(sale.delivery_collected or 0))
        if sale.delivery_status == "delivered":
            rows.append(["", "", "", label("Collected at the door"), f"{collected:.2f}"])
            if total - collected > 0 and sale.payment_method != "credit":  # a credit sale already shows its debt above
                rows.append(["", "", "", "On account", f"{total - collected:.2f}"])
        else:
            rows.append(["", "", "", label("To collect at the door"), f"{max(Decimal('0'), total - collected):.2f}"])
    if sale.status == "refunded" and getattr(sale, "refund_debt_cancelled", None) is not None:
        # a paid-then-refunded customer gets his money back; only the still-unpaid remainder cancelled debt,
        # and the receipt shows both (NULL on older rows: their split is not known)
        cancelled = D(sale.refund_debt_cancelled)
        rows.append(["", "", "", "Refunded in cash", f"{D(sale.total_amount) - cancelled:.2f}"])
        if cancelled > 0:
            rows.append(["", "", "", label("Debt cancelled"), f"{cancelled:.2f}"])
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
    base = "PCSans" if fonts else "Helvetica"
    bold = "PCSans-Bold" if fonts else "Helvetica-Bold"
    extra = _shop_line(settings, False, base, bold, TA_LEFT, fonts)
    extra += _eta_block(eta, "PCSans" if fonts else "Helvetica", "PCSans-Bold" if fonts else "Helvetica-Bold",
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
    if state == "missing":
        # The setting's own name stays out of the Arabic sentence: a Latin key inside RTL text breaks the line's
        # direction and makes a paper an inspector reads look sloppy. It prints on its own line below
        # (receipt_eta_detail) where it reads left to right as the key it is.
        return ("E-invoice: not configured. Nothing was submitted.",
                "الإيصال الإلكتروني: ناقص إعداد. مفيش حاجة اتبعتت.")
    return ("E-invoice: not submitted yet.", "الإيصال الإلكتروني لسه ما اتبعتش.")


def receipt_eta_detail(eta: dict[str, str]) -> str:
    """The Latin line under the notice: which settings are missing, in the names the settings screen uses.

    It is kept apart from the sentence so it prints as one left-to-right line on an 80mm slip as well as on the
    A4 page, instead of being spliced into the middle of an Arabic sentence (#1780).
    """
    if str(eta.get("state", "") or "").strip().lower() != "missing":
        return ""
    detail = str(eta.get("state_detail", "") or "").strip()
    return f"Missing: {detail}" if detail else "Missing: settings"


def receipt_identity_rows(eta: dict[str, str]) -> List[tuple[str, str]]:
    """The lines a legal e-receipt carries besides its items (Law 206/2020 art. 37, Executive Regulations art. 42).

    An empty value is left out rather than printed as a blank field: a page that says "Registration no. (RIN):" with
    nothing after it looks complete and is not, so the missing piece stays visibly missing.
    """
    if receipt_eta_notice(eta)[0]:
        return []  # no identity block at all: a page that is not an e-receipt must not look like one
    rows = [
        ("Seller", eta.get("seller_name", "")),
        ("Address", eta.get("seller_address", "")),
        ("Registration no. (RIN)", eta.get("rin", "")),
        ("Branch code", eta.get("branch_code", "")),
        ("POS serial", eta.get("pos_serial", "")),
        ("Buyer", eta.get("buyer_name", "")),
        ("Buyer ID", eta.get("buyer_id", "")),
        ("Payment method", eta.get("payment", "")),
        ("Reference", eta.get("reference", "")),
        ("E-receipt UUID", eta.get("uuid", "")),
    ]
    out = [(label, str(value).strip()) for label, value in rows if str(value or "").strip()]
    if not str(eta.get("uuid", "") or "").strip():
        out.append(("E-invoice", "not submitted"))
    return out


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


def _eta_notice_box(notice: tuple[str, str], base_font: str, bold_font: str, align, use_font: bool = False,
                    notice_eta: Optional[dict[str, str]] = None, lang: str = "en") -> List:
    """A boxed warning in place of the identity block: the difference from an e-receipt shows in the shape."""
    # 10pt, not 8.4: at the size a slip is read (and printed) the two dots of ق and the single dot of ف beside it
    # merged into one blob and the word read as another word. The warning has to be legible more than it has to be
    # small.
    style = ParagraphStyle("etan", fontName=bold_font, fontSize=10, leading=12.6, alignment=align)
    ar_style = ParagraphStyle("etana", parent=style)
    english, arabic = notice[0], notice[1]
    if lang == "ar" and arabic:
        # the Arabic paper leads with its own warning; the English line stays under it
        lines = [_identity_paragraph(arabic, style, use_font), _identity_paragraph(english, style, use_font)]
    else:
        lines = [_identity_paragraph(english, style, use_font)]
        if arabic:
            lines.append(_identity_paragraph(arabic, ar_style, use_font))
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
    if notice[0]:
        return _eta_notice_box(notice, base_font, bold_font, align, use_font, eta, lang)
    rows = receipt_identity_rows(eta)
    qr = receipt_qr_drawing(eta.get("qr", ""))
    if not rows and qr is None:
        return []
    style = ParagraphStyle("etav", fontName=base_font, fontSize=7.6, leading=9.8, alignment=align)
    label_style = ParagraphStyle("etal", parent=style, fontName=bold_font)
    body = [[_identity_paragraph(label, label_style, use_font), _identity_paragraph(value, style, use_font)]
            for label, value in rows]
    identity = Table(body, colWidths=[104, 316])
    identity.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
    ]))
    cells = [[identity, qr]] if qr is not None else [[identity]]
    outer = Table(cells, colWidths=[428, 104] if qr is not None else [532])
    outer.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    return [outer]


def shop_tax_number(settings: Mapping[str, str]) -> str:
    """The pharmacy's tax registration number, read in one place.

    It is the live setting today. When the purchase side carries a frozen identity of its own, this is the one line
    that changes, and every document follows it instead of each caller picking its own source.
    """
    return (settings.get("tax_number") or "").strip()


def shop_identity_extra(settings: dict, lang: str = "en") -> List:
    """Who issued the paper, and its tax registration, for documents that are not receipts.

    A credit note handed to a supplier carried neither the pharmacy's name nor its tax registration, and a document
    that moves money between two companies has to say which company issued it (#2109). A value the settings do not
    hold is left out rather than printed as an empty label: a page that says "Tax registration:" with nothing after
    it looks complete and is not.
    """
    ar = lang == "ar"
    fonts = _register_fonts()
    ar_fonts = ar and _register_arabic_fonts()
    base = ("PCAr" if ar_fonts else "PCSans") if fonts else "Helvetica"
    bold = ("PCAr-Bold" if ar_fonts else "PCSans-Bold") if fonts else "Helvetica-Bold"
    align = TA_RIGHT if ar else TA_LEFT
    name = ((settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en")) if ar
            else (settings.get("pharmacy_name_en") or settings.get("pharmacy_name_ar") or "")).strip()
    out = []
    if name:
        style = ParagraphStyle("shopname", fontName=bold, fontSize=10.5, leading=13, alignment=align)
        out.append(_identity_paragraph(name, style, fonts))
    return out + _shop_line(settings, ar, base, bold, align, fonts)


def _shop_line(settings: dict, ar: bool, base_font: str, bold_font: str, align, use_font: bool = False) -> List:
    """The shop's tax registration and phone, printed when the settings hold them and omitted when they do not.

    `tax_number` was collected in the settings and printed on no paper at all, so a wrong number sat there unseen.
    The receipt and the return slip say it when it is set, and say nothing rather than an empty label when it is not.
    There is no pharmacy address setting in this product: the only addresses stored are the branches' own.
    """
    parts = []
    tax = shop_tax_number(settings)
    phone = (settings.get("phone") or "").strip()
    if tax:
        parts.append(("الرقم الضريبي: " if ar else "Tax registration: ") + tax)
    if phone:
        parts.append(("هاتف: " if ar else "Phone: ") + phone)
    if not parts:
        return []
    style = ParagraphStyle("shopline", fontName=base_font, fontSize=7.8, leading=10.4, alignment=align)
    return [_identity_paragraph(" | ".join(parts), style, use_font)]


def _tax_statement(sale, ar: bool, base: str, align, use_font: bool) -> List:
    """One line saying what the bill's VAT is, in the shape the bill has.

    A bill of one kind says it once. An all-exempt bill - the ordinary bill in a pharmacy - carries `Tax: exempt` and
    no mark on any line, so fifteen exempt items do not print the same word fifteen times; a bill entirely at zero
    rate says that; a bill entirely at the shop rate says nothing, because the tax line already carries the figure. A
    mixed bill keeps the sentence that explains why the tax line covers only part of the goods, and there the lines
    carry their own marks.
    """
    treatments = {(getattr(it, "tax_treatment", None) or "shop") for it in sale.items}
    if len(treatments) > 1:
        text = "الضريبة على الأصناف الخاضعة بس" if ar else "VAT applies to taxable items only"
    elif treatments == {"exempt"}:
        text = "الضريبة: معفى" if ar else "Tax: exempt"
    elif treatments == {"zero"}:
        text = "الضريبة: صفر٪" if ar else "Tax: zero-rated"
    else:
        return []
    style = ParagraphStyle("mixednote", fontName=base, fontSize=7.8, leading=10.4, alignment=align)
    return [Spacer(1, 6), _identity_paragraph(text, style, use_font)]


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str], eta: Optional[dict[str, str]] = None,
                           lang: str = "en") -> bytes:
    """The customer's slip. `lang="ar"` prints it in Arabic - title, headers, item names, customer and totals - in a
    font that has Arabic glyphs and with a ToUnicode map that gives the letters back to anything reading the text out
    of the PDF (#1497). The English paper is unchanged word for word."""
    ar = lang == "ar"
    pharmacy_name = ((settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en")) if ar
                     else settings.get("pharmacy_name_en", "PharmaCore Pharmacy"))
    headers = (["الصنف", "التشغيلة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"] if ar
               else ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"])
    rows = _sale_receipt_rows(sale, lang)
    subtitle = (
        (f"فاتورة: {sale.invoice_number} | التاريخ: {sale.created_at.strftime('%Y-%m-%d %H:%M')} | "
         f"الدفع: {_word_ar(payment_label(sale), _SALE_PAYMENT_AR)} | "
         f"الحالة: {_word_ar(sale.status, _SALE_STATUS_AR)}") if ar else
        (f"Invoice: {sale.invoice_number} | Date: {sale.created_at.strftime('%Y-%m-%d %H:%M')} | "
         f"Payment: {payment_label(sale)} | Status: {sale.status.upper()}")
    )
    customer = getattr(sale, "customer", None)
    if customer is not None:
        customer_name = (getattr(customer, "name_ar", "") or customer.name_en) if ar else customer.name_en
        rows.insert(0, ["", "", "", "العميل" if ar else "Customer", customer_name])
    fonts = _register_fonts()
    ar_fonts = ar and _register_arabic_fonts()
    base = ("PCAr" if ar_fonts else "PCSans") if fonts else "Helvetica"
    bold = ("PCAr-Bold" if ar_fonts else "PCSans-Bold") if fonts else "Helvetica-Bold"
    extra = _shop_line(settings, ar, base, bold, TA_RIGHT if ar else TA_LEFT, fonts)
    extra += _eta_block(eta, base, bold, TA_RIGHT if ar else TA_LEFT, fonts, lang=lang) if eta else []
    title = f"{pharmacy_name} — إيصال بيع" if ar else f"{pharmacy_name} — Sales Receipt"
    # the note lines up with the figures column on both papers: an English slip whose totals sit on the right and
    # whose only sentence sits hard against the left margin reads like two documents stapled together
    note = _tax_statement(sale, ar, base, TA_RIGHT, fonts or ar_fonts)
    return build_pdf_report(title, subtitle, headers, rows, lang=lang, extra=extra, arabic_face=ar, after=note)
