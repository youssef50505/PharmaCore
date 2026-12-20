"""PDF output: the RTL text shaper, the report table builder, and the sale and return receipts.
Moved out of shared/services.py so the ORM helpers and the PDF stack do not share a module; services.py
re-exports every name here, so existing imports keep working."""
import io
import json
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
from app.shared.eta_identity import branch_identity
from app.shared.print_format import document_datetime, document_digits, document_money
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


def build_pdf_report(title: str, subtitle: str, headers: List[str], rows: List[List[str]], lang: str = "en",
                     extra: Optional[List] = None, arabic_face: bool = False,
                     span_summary_rows: bool = False) -> bytes:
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
    head = [para(h, head_style) for h in headers]
    body = [[para(c, num_style if _is_figure(c) else cell_style) for c in r] for r in rows]
    if rtl:
        head.reverse()
        for r in body:
            r.reverse()
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f766e")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 3 if wide else 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3 if wide else 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    if span_summary_rows:
        # A summary row (Subtotal, Discount, Tax, TOTAL, Paid/Change) carries a label and a figure and nothing in the
        # columns before them. Drawn as ordinary cells those three or four empty bordered boxes read on paper as a table
        # with missing data, not as the block of totals under it. Spanning them keeps the columns above at the widths
        # they already have, because the item rows still set those widths (#2098).
        for r_idx, row in enumerate(rows, start=1):
            lead = 0
            while lead < len(row) - 2 and not str(row[lead]).strip():
                lead += 1
            if lead >= 2:
                # an Arabic paper is laid out right to left, so its empty cells are the last ones after the reversal
                left = len(row) - lead if rtl else 0
                style_cmds.append(("SPAN", (left, r_idx), (left + lead - 1, r_idx)))
    table = Table([head] + body, repeatRows=1)
    table.setStyle(TableStyle(style_cmds))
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
    # the same words unit_qty uses: "box" has no "s", it has "boxes" (#1775)
    one, many = _UNIT_WORDS.get(sold, (sold, sold))
    word = one if q == 1 else many
    if sold == "strip":
        tps = int(getattr(it, "tablets_per_strip", 0) or 0)
        if tps:
            return f"{_qty_text(q)} {word} ({_qty_text(q * tps)} tablets)"
    return f"{_qty_text(q)} {word}"


def _receipt_line_gross(it) -> Decimal:
    """The line's amount before its own discount: the figure its receipt row prints.

    The row is the gross and the Subtotal row is the gross, so the item rows add up to the Subtotal and the one
    Discount row below them takes every discount off once. Printing the net on the row instead left the table a
    piastre short of its own Subtotal on every bill that discounted a line (#2088, #2098)."""
    return (D(str(it.line_total or 0)) + D(str(getattr(it, "discount_amount", 0) or 0))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)


def sold_unit_price_text(it, amount=None) -> str:
    """The price of one unit as rung, at the precision that makes the printed row multiply out.

    A tablet line of a 36.50 box is 1.5208 a tablet. Printed as 1.52, twelve tablets read 18.24 against an amount of
    18.25, and the customer is left holding a slip that does not add up. The stored figures are right, so the paper
    prints the price at the precision that makes its own row true. `amount` is the figure the row prints (the line's
    gross, see `_receipt_line_gross`); a line whose amount carries a discount cannot be made true by precision alone,
    and that one keeps its two decimals."""
    price = getattr(it, "sold_unit_price", None)
    if price is None:
        return f"{it.unit_price:.2f}"  # a line sold before the unit was recorded prints exactly as it did
    per = D(str(price))
    q = D(str(getattr(it, "sold_quantity", None) or getattr(it, "quantity", None) or 0))
    amount = (D(str(amount)) if amount is not None else D(str(it.line_total or 0))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP)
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


_QTY_WITH_NOTE = re.compile(r"^\s*(?P<count>\S+)\s+(?P<unit>\S+)\s*\((?P<note>[^()]*)\)\s*$")


def _qty_ar(text: str) -> str:
    """`1 box` said in Arabic; a unit the map does not know is left exactly as it was written.

    A strip sale prints the tablet count beside the strip - `sold_unit_qty` hands back "1 strip (12 tablets)" - and
    the word after the first space is then `strip (12 tablets)`, which is in no map: the whole cell came back in
    English on a paper that is otherwise Arabic (#2653). The parenthetical is read the same way as the rest of the
    cell, so the count inside it and the unit it names are translated too."""
    raw = str(text)
    note = _QTY_WITH_NOTE.match(raw)
    if note:
        count, unit = note.group("count"), note.group("unit")
        inner_count, _, inner_unit = note.group("note").strip().partition(" ")
        unit_ar = _UNIT_AR.get(unit.lower())
        inner_ar = _UNIT_AR.get(inner_unit.strip().lower())
        if unit_ar and inner_ar and inner_count.strip():
            return f"{count} {unit_ar} ({inner_count.strip()} {inner_ar})"
        return raw
    number, _, unit = raw.partition(" ")
    return f"{number} {_UNIT_AR[unit.lower()]}" if unit.lower() in _UNIT_AR else raw


def money_cell(amount, ar: bool) -> str:
    """A money cell on a paper: the amount at two decimals and the currency in the paper's language.

    Every row that prints a currency goes through here, so the cells cannot drift apart one f-string at a time
    (#2653). The value is the logical string - the number first, the currency after it - and the Arabic paper's
    right-to-left layout puts the number at the reading edge, where a reader meets it first."""
    return f"{D(amount):.2f} {'ج.م' if ar else 'EGP'}"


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

    rows = [
        [
            # an exempt line says so on its own row: on a mixed bill the customer has to be able to see which item
            # carried the VAT and which did not (the totals below only show the invoice's tax)
            (f"{name(it)} (معفى)" if ar else f"{name(it)} (exempt)")
            if getattr(it, "tax_treatment", None) == "exempt" else name(it),
            it.batch_number or "-",
            sold_unit_qty(it) if not ar else _qty_ar(sold_unit_qty(it)),
            sold_unit_price_text(it, _receipt_line_gross(it)),
            # the line prints its gross, and the Subtotal row is the gross of the lines, so the customer adding the
            # item rows lands on the Subtotal row exactly; the Discount row below takes every discount off once
            # (#2088, #2098)
            f"{_receipt_line_gross(it):.2f}",
        ]
        for it in sale.items
    ]
    rows.append(["", "", "", label("Subtotal"), f"{sale.subtotal:.2f}"])
    # every discount on the invoice, in one row: the one put on the invoice and the ones put on its lines, which the
    # line amounts above carry (they print as rung) so that the table adds up to the subtotal (#2088)
    total_discount = D(sale.discount_amount) + sum((D(getattr(it, "discount_amount", 0) or 0) for it in sale.items),
                                                   Decimal("0"))
    if total_discount > 0:
        rows.append(["", "", "", label("Discount"), f"-{total_discount:.2f}"])
    if sale.tax_amount > 0:
        rows.append(["", "", "", label("Tax"), f"{sale.tax_amount:.2f}"])
    rows.append(["", "", "", label("TOTAL"), money_cell(sale.total_amount, ar)])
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


# The return receipt is handed to the customer, so it prints in the language it was asked for (#1768): the words
# below, and the figures and the date through app.shared.print_format, the same rule every printed document follows.
# The English column is the paper this voucher has always been - the strings here are the ones the tests pin, so a
# receipt printed without a language cannot change by a byte.
_RETURN_RECEIPT_LABELS = {
    "en": {"title": "Return Receipt",
           "headers": ["Medicine", "Batch", "Unit", "Qty", "Price (EGP)", "Amount (EGP)"],
           "total": "Refund total", "insurer": "Insurer share", "cash": "Paid in cash",
           "debt": "Settled against balance",
           "net": "Net", "vat": "VAT",
           "return": "Return", "invoice": "Invoice", "date": "Date", "refund": "Refund", "customer": "Customer",
           "currency": "EGP",
           "units": {"box": "box", "strip": "strip", "tablet": "tablet"},
           "conditions": {"opened": "opened", "damaged": "damaged", "expired": "expired"},
           "rails": {"cash": "CASH", "card": "CARD", "wallet": "WALLET", "instapay": "INSTAPAY", "bank": "BANK",
                     "cheque": "CHEQUE", "insurance": "INSURANCE"}},
    "ar": {"title": "إيصال مرتجع",
           "headers": ["الدواء", "الباتش", "الوحدة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"],
           "total": "إجمالي المرتجع", "insurer": "حصة شركة التأمين", "cash": "المدفوع كاش",
           "debt": "سداد على الحساب",
           "net": "صافي", "vat": "ضريبة القيمة المضافة",
           "return": "مرتجع", "invoice": "فاتورة", "date": "التاريخ", "refund": "طريقة الاسترداد",
           "customer": "العميل",
           "currency": "ج.م",
           "units": {"box": "علبة", "strip": "شريط", "tablet": "قرص"},
           "conditions": {"opened": "مفتوح", "damaged": "تالف", "expired": "منتهي"},
           "rails": {"cash": "كاش", "card": "بطاقة", "wallet": "محفظة", "instapay": "إنستاباي", "bank": "تحويل بنكي",
                     "cheque": "شيك", "insurance": "تأمين"}},
}


def _lang_key(lang) -> str:
    """The paper's language: Arabic only when it was asked for by name, English for anything else."""
    return "ar" if str(lang or "").strip().lower() == "ar" else "en"


def _receipt_labels(lang: str) -> dict:
    return _RETURN_RECEIPT_LABELS[_lang_key(lang)]


def _return_rails(ret) -> dict:
    """The stored per-rail split of a return, or {} when the row carries none (its own refund_method is the rail)."""
    raw = getattr(ret, "rails", None)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    out = {}
    for method, amount in parsed.items():
        try:
            value = D(amount)
        except Exception:
            continue
        if value > 0:
            out[str(method)] = value
    return out


def _rcpt_money(value, lang: str) -> str:
    """A line figure on the voucher: the shape the English paper has always printed, Arabic-Indic digits for Arabic."""
    return f"{D(value):.2f}" if _lang_key(lang) == "en" else document_money(D(value), "ar")


def _rcpt_total(value, lang: str) -> str:
    """The refund total: the one figure on the paper that carries its currency."""
    if _lang_key(lang) == "en":
        return money_cell(D(value), False)
    return f"{document_money(D(value), 'ar')} {_receipt_labels(lang)['currency']}"


def _refund_label(ret, lang: str = "en") -> str:
    """The rail a return went back on; a split-tender sale's return lists each rail with its amount."""
    lab = _receipt_labels(lang)
    rails = _return_rails(ret)
    if rails:
        return " + ".join(f"{lab['rails'].get(str(m).lower(), str(m).upper())} {_rcpt_money(v, lang)}"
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


CONDITION_LABELS = {"sellable": "", "opened": "opened", "damaged": "damaged", "expired": "expired"}


def unit_with_condition(item, lang: str = "en") -> str:
    """The unit column of a return line: the unit, and the condition it came back in when that is not sellable."""
    lab = _receipt_labels(lang)
    unit = lab["units"].get(str(item.unit or "box").lower(), str(item.unit or "box"))
    condition = (getattr(item, "condition", None) or "sellable")
    label = lab["conditions"].get(condition, CONDITION_LABELS.get(condition, ""))
    return f"{unit} ({label})" if label else unit


def _return_receipt_rows(ret, lang: str = "en") -> List[List[str]]:
    """The return receipt's table rows (the PDF builder and the tests share them), in the language asked for."""
    lab = _receipt_labels(lang)
    money = lambda value: _rcpt_money(value, lang)  # noqa: E731 - one shape for every figure on the paper
    rows = [
        [
            (i.medicine.name_ar or i.medicine.name_en) if _lang_key(lang) == "ar" and i.medicine else
            (i.medicine.name_en if i.medicine else ""),
            return_batch_number(i),
            # what condition the goods came back in, on the paper: a damaged or opened unit is refunded and stays off
            # the sellable shelf, and the voucher is the customer's copy of that (#2014). A sellable line, and every
            # row written before the column existed, prints the unit alone.
            unit_with_condition(i, lang),
            str(i.quantity) if _lang_key(lang) == "en" else document_digits(str(i.quantity), "ar"),
            money(refund_unit_price_text(i.amount, i.quantity)),
            money(i.amount),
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
        rows.append(["", "", "", "", lab["net"], money(refund - refund_tax)])
        rows.append(["", "", "", "", lab["vat"], money(refund_tax)])
    rows.append(["", "", "", "", lab["total"], _rcpt_total(refund, lang)])
    if getattr(ret, "company_part", None) and D(ret.company_part) > 0:
        rows.append(["", "", "", "", lab["insurer"], money(D(ret.company_part))])
    if getattr(ret, "debt_part", None) is not None:
        # what came back and how it was settled, both on the paper (#1711): the part that paid the balance down and
        # the part handed over at the counter, so the customer can do the arithmetic (NULL on older rows)
        settled = D(ret.debt_part)
        cash_out = D(ret.refund_amount) - D(ret.company_part or 0) - settled
        rows.append(["", "", "", "", lab["cash"], money(cash_out)])
        if settled > 0:
            rows.append(["", "", "", "", lab["debt"], money(settled)])
    return rows


def return_receipt_document(ret, settings: dict[str, str], lang: str = "en") -> dict:
    """The return receipt's words and figures - what the PDF is built from, and what the tests read (#1768).

    A document handed to a customer prints in the language it was asked for: the words, the date and every figure
    through app.shared.print_format, so an Arabic credit note carries Arabic-Indic digits like the rest of the paper.
    """
    lab = _receipt_labels(lang)
    invoice = ret.sale.invoice_number if ret.sale else ""
    return {"title": lab["title"], "subtitle": return_receipt_subtitle(ret, invoice, lang),
            "headers": list(lab["headers"]), "rows": _return_receipt_rows(ret, lang)}


def build_return_receipt_pdf(ret, settings: dict[str, str], eta: Optional[dict[str, str]] = None,
                             lang: str = "en") -> bytes:
    doc = return_receipt_document(ret, settings, lang)
    pharmacy_name = ((settings.get("pharmacy_name_ar") if _lang_key(lang) == "ar" else "") or
                     settings.get("pharmacy_name_en", "PharmaCore Pharmacy"))
    fonts = _register_fonts()
    base = "PCSans" if fonts else "Helvetica"
    bold = "PCSans-Bold" if fonts else "Helvetica-Bold"
    extra = _shop_line(settings, False, base, bold, TA_LEFT, fonts)
    extra += _eta_block(eta, "PCSans" if fonts else "Helvetica", "PCSans-Bold" if fonts else "Helvetica-Bold",
                        TA_LEFT, fonts) if eta else []
    return build_pdf_report(f"{pharmacy_name} — {doc['title']}", doc["subtitle"], doc["headers"], doc["rows"],
                            lang=_lang_key(lang), extra=extra, span_summary_rows=True,
                            arabic_face=_lang_key(lang) == "ar")


def return_receipt_subtitle(ret, invoice: str, lang: str = "en") -> str:
    """The voucher's header line: who brought the goods back and how the money was settled.

    Both halves of the settlement are printed, the part that paid the balance down and the part handed over, so a
    cash refund and a settled balance can never look alike on the paper (#1711).
    """
    lab = _receipt_labels(lang)
    ar = _lang_key(lang) == "ar"
    unit = f" {lab['currency']}"
    figure = (lambda value: f"{document_money(D(value), 'ar')}{unit}") if ar else (lambda value: f"{D(value):.2f}{unit}")
    when = document_datetime(ret.created_at, "ar") if ar else ret.created_at.strftime("%Y-%m-%d %H:%M")
    customer = getattr(ret, "customer", None)
    who = f" | {lab['customer']}: {customer.name_ar or customer.name_en}" if customer is not None and ar else (
        f" | {lab['customer']}: {customer.name_en or customer.name_ar}" if customer is not None else "")
    split = ""
    if getattr(ret, "debt_part", None) is not None:
        settled = D(ret.debt_part)
        cash_out = D(ret.refund_amount) - D(ret.company_part or 0) - settled
        split = f" | {lab['debt']}: {figure(settled)} | {lab['cash']}: {figure(cash_out)}"
    return (
        f"{lab['return']}: RET-{ret.id:05d} | {lab['invoice']}: {invoice} | {lab['date']}: {when} | "
        f"{lab['refund']}: {_refund_label(ret, lang)}{who}{split}"
    )


def payment_label(sale) -> str:
    """How the bill was paid, on the receipt's header line: every rail of a split tender, not only the largest."""
    legs = [(p.method or "", D(p.amount)) for p in (getattr(sale, "payments", None) or [])
            if (p.method or "") != "insurance" and D(p.amount) > 0]
    if len(legs) > 1:
        return " + ".join(method.upper() for method, _ in legs)
    return (sale.payment_method or "cash").upper()


def receipt_copy_line(when, lang: str = "en") -> str:
    """The stamp on a second or later print of one invoice (#1700).

    The date it prints is the print's own, not the sale's: two papers that differ only by a marker buried in the
    header's metadata cannot be told apart at a glance, which is the whole point of the marker."""
    stamp = when.strftime("%Y-%m-%d %H:%M")
    return f"نسخة — طُبعت {stamp}" if str(lang).lower() == "ar" else f"COPY - printed {stamp}"


def receipt_refund_line(returns, lang: str = "en", insurer: str = "") -> str:
    """What came back on a refunded invoice - each part by name, and the day - one clause per return (#1700).

    A reprint that only says "Status: REFUNDED" above the original total leaves the customer unable to tell what he
    got back and on which rail.

    Every figure is read from the return's own stored parts: the per-rail split in `SaleReturn.rails`, the insurer's
    share in `company_part`, the balance it paid down in `debt_part`. Nothing is derived by subtracting from
    `refund_amount`: on a plain cash sale that arithmetic happens to land on the cash, and it stops landing the day a
    refund goes back over a wallet or against a balance, so the paper would print a figure stored nowhere. An insured
    refund is the case that showed it: the paper said "Refunded: 68.00 EGP by cash" when 34.00 was cash and 34.00 went
    back to the insurer (#1708). A row written before `rails` existed falls back to its single `refund_method` at the
    figure the drawer counts (`shift_read_model.return_cash_part`), and when the named parts do not add up to
    `refund_amount` the paper says a part is not distributed instead of printing a number that completes it."""
    ar = str(lang).lower() == "ar"
    clauses = []
    for ret in returns:
        when = ret.created_at.strftime("%Y-%m-%d %H:%M")
        refund = D(ret.refund_amount)
        company = D(getattr(ret, "company_part", 0) or 0)
        debt_part = getattr(ret, "debt_part", None)
        debt = D(debt_part) if debt_part is not None else None
        parts = []  # (amount, label)
        rails = _return_rails(ret)
        if rails:
            for method, amount in rails.items():
                parts.append((amount, _word_ar(method, _SALE_PAYMENT_AR) if ar else f"by {method}"))
        else:
            # no stored split: the row's own method is its one rail, at the figure the drawer hands back
            method = str(getattr(ret, "refund_method", "") or "cash")
            handed_back = refund - company - (debt or Decimal("0"))
            if handed_back > 0:
                parts.append((handed_back, _word_ar(method, _SALE_PAYMENT_AR) if ar else f"by {method}"))
        if company > 0:
            parts.append((company, (f"لـ {insurer}" if insurer else "للتأمين") if ar
                          else (f"to {insurer}" if insurer else "to the insurer")))
        if debt is not None and debt > 0:
            parts.append((debt, "سداد على الحساب" if ar else "settled against the balance"))
        unit = "ج.م" if ar else "EGP"
        body = ("، " if ar else ", ").join(f"{amount:.2f} {unit} {label}" for amount, label in parts)
        if sum((amount for amount, _label in parts), Decimal("0")) != refund:
            gap = (f"جزء من {refund:.2f} ج.م مش موزّع" if ar
                   else f"part of {refund:.2f} EGP is not distributed")
            body = f"{body}؛ {gap}" if (ar and body) else f"{body}, {gap}" if body else gap
        clauses.append(f"{body} بتاريخ {when}" if ar else f"{body} on {when}")
    return ("المرتجع: " if ar else "Refunded: ") + ("؛ " if ar else "; ").join(clauses)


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
    style = ParagraphStyle("etan", fontName=bold_font, fontSize=8.4, leading=10.6, alignment=align)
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


def shop_identity_extra(settings: dict, lang: str = "en", identity_note: str = "") -> List:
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
    out += _shop_line(settings, ar, base, bold, align, fonts)
    return out + _identity_note_line(identity_note, base, align, fonts)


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


_SELLER_LABELS = {
    "en": {"seller": "Seller", "tax": "Tax registration", "address": "Address", "phone": "Phone"},
    "ar": {"seller": "المُصدر", "tax": "الرقم الضريبي", "address": "العنوان", "phone": "هاتف"},
}


def seller_identity_rows(settings: Mapping[str, str], branch=None, lang: str = "en") -> List[tuple[str, str]]:
    """Who issued this paper: the shop's name, its tax registration, the branch's address and its phone.

    A purchase order goes to a supplier and a customer statement goes to a customer; neither carried the seller at
    all, so a supplier holding the order could not tell which registered shop it came from (#2594). The four values
    come from the same settings the receipts read, and an empty one is left out rather than printed as a blank label
    (#1756): a page that says "Tax registration:" with nothing after it looks complete and is not.

    There is no pharmacy address setting in this product, so the address is the branch's own, the same one the
    e-receipt prints.
    """
    ar = str(lang).lower().startswith("ar")
    labels = _SELLER_LABELS["ar" if ar else "en"]
    name = (settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en") or "") if ar else \
        (settings.get("pharmacy_name_en") or settings.get("pharmacy_name_ar") or "")
    identity = branch_identity(settings, branch)
    address = " ".join(x for x in (
        identity.get("street"), identity.get("building_number"), identity.get("region_city"),
        identity.get("governorate"), identity.get("postal_code"),
    ) if x)
    rows = [
        (labels["seller"], (name or "").strip()),
        (labels["tax"], shop_tax_number(settings)),
        (labels["address"], address.strip()),
        (labels["phone"], (settings.get("phone") or "").strip()),
    ]
    return [(label, value) for label, value in rows if value]


def seller_block(settings: Mapping[str, str], note: str = "", lang: str = "en", branch=None) -> List:
    """The seller block as flowables, with the sentence a paper carries when the identity was not frozen at issue."""
    ar = str(lang).lower().startswith("ar")
    fonts = _register_fonts()
    base = "PCSans" if fonts else "Helvetica"
    align = TA_RIGHT if ar else TA_LEFT
    style = ParagraphStyle("seller", fontName=base, fontSize=8.6, leading=11.6, alignment=align)
    out = [_identity_paragraph(f"{label}: {value}", style, fonts) for label, value in
           seller_identity_rows(settings, branch, lang)]
    return out + _identity_note_line(note, base, align, fonts)


def _identity_note_line(text: str, base_font: str, align, use_font: bool = False) -> List:
    """The line a document carries when its identity was never frozen (#2245, #2462).

    A paper issued before the identity was stored cannot be recovered: the identity it was issued under was never
    written down. It keeps printing the current settings and says so on its own line, because a reprint that
    silently shows today's identity is the defect the frozen row exists to remove. The sentence is the same on every
    document and it is never left out.
    """
    if not text:
        return []
    style = ParagraphStyle("idnote", fontName=base_font, fontSize=7.0, leading=9.2, alignment=align,
                           textColor=colors.HexColor("#8a1c1c"))
    return [_identity_paragraph(text, style, use_font)]


def _copy_marker_box(text: str, bold_font: str, align, use_font: bool = False) -> List:
    """The copy stamp as its own boxed line (#1700).

    It is a box rather than a clause appended to the header line for two reasons a reader sees immediately: a clause
    among the invoice's metadata reads as more metadata, and on the Arabic paper a Latin clause inside the Arabic
    header breaks the line's direction, so the refund and copy clauses jumped to the left edge and the header's own
    fields lost their order."""
    style = ParagraphStyle("copy", fontName=bold_font, fontSize=9.6, leading=12.6, alignment=align,
                           textColor=colors.HexColor("#9F1239"))
    # The box hugs its own words and sits on the paper's reading edge, so it reads as a stamp and not as a table row
    # that lost its columns: a full-width band with the words pushed to one end is the shape #2098 removed from the
    # totals rows.
    shaped = shape_ar(str(text)) if (use_font and re.search(r"[\u0600-\u06FF]", str(text))) else str(text)
    width = min(pdfmetrics.stringWidth(shaped, bold_font, 9.6) + 20, 532)
    box = Table([[_identity_paragraph(text, style, use_font)]], colWidths=[width],
                hAlign="RIGHT" if align == TA_RIGHT else "LEFT")
    box.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 1.1, colors.HexColor("#FB7185")),
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FFF1F2")),
        ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return [box, Spacer(1, 5)]


def _refund_note_line(text: str, bold_font: str, align, use_font: bool = False) -> List:
    """The refund clause on its own line, above the items, where a reprint of a refunded invoice says what came back."""
    style = ParagraphStyle("rfnd", fontName=bold_font, fontSize=8.8, leading=11.4, alignment=align,
                           textColor=colors.HexColor("#9A3412"))
    return [_identity_paragraph(text, style, use_font), Spacer(1, 3)]


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str], eta: Optional[dict[str, str]] = None,
                           lang: str = "en", identity_note: str = "",
                           copy_line: Optional[str] = None, refund_line: Optional[str] = None) -> bytes:
    """The customer's slip. `lang="ar"` prints it in Arabic - title, headers, item names, customer and totals - in a
    font that has Arabic glyphs and with a ToUnicode map that gives the letters back to anything reading the text out
    of the PDF (#1497). The English paper is unchanged word for word.

    `copy_line` marks a second or later print: two papers with one invoice number and no marker leave the pharmacy
    unable to say which is the original (#1700). `refund_line` says what came back to the customer - amount, rail and
    date - because a reprint of a refunded sale otherwise shows the original total with nothing about the refund."""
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
    extra: List = []
    if copy_line:
        extra += _copy_marker_box(copy_line, bold, TA_RIGHT if ar else TA_LEFT, fonts)
    if refund_line:
        extra += _refund_note_line(refund_line, bold, TA_RIGHT if ar else TA_LEFT, fonts)
    extra += _shop_line(settings, ar, base, bold, TA_RIGHT if ar else TA_LEFT, fonts)
    extra += _identity_note_line(identity_note, base, TA_RIGHT if ar else TA_LEFT, fonts)
    extra += _eta_block(eta, base, bold, TA_RIGHT if ar else TA_LEFT, fonts, lang=lang) if eta else []
    title = f"{pharmacy_name} — إيصال بيع" if ar else f"{pharmacy_name} — Sales Receipt"
    return build_pdf_report(title, subtitle, headers, rows, lang=lang, extra=extra, arabic_face=ar,
                            span_summary_rows=True)
