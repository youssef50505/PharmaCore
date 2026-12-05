import io
import re
import sys
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Tuple
from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session, object_session
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.enums import TA_LEFT, TA_RIGHT, TA_CENTER
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from app.core import clock
from app.core.database import IS_SQLITE
from app.models import Medicine, MedicineBatch, Sale, SequenceCounter, SystemSetting

TWOPLACES = Decimal("0.01")


MAX_TERMS_DAYS = 3650  # ten years: far beyond any real term, and a due date that always fits in a date


def payment_terms_days(terms: str) -> int:
    """'Net 30' -> 30, 'Net 45' -> 45, 'Cash on Delivery' -> 0 (due on receipt).
    A typo with a huge number is capped, so the payables aging never fails on a date overflow."""
    m = re.search(r"(\d+)", terms or "")
    return min(int(m.group(1)), MAX_TERMS_DAYS) if m else 0


def D(val) -> Decimal:
    """Exact Decimal conversion for financial arithmetic."""
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val or 0))


def money_round(val: Decimal) -> Decimal:
    return D(val).quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def money_float(val: Decimal) -> float:
    f = float(money_round(val))
    return 0.0 if f == 0 else f  # a sub-mill rounding must not surface as -0.0 (a refund that exactly cancels a sale)


_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?$")


def sanitize_csv_cell(value) -> str:
    """Mitigate CSV / Excel Formula Injection (OWASP): prefix a cell that starts with = + - @ TAB CR with a
    single quote. Plain numbers such as -50.00 are left alone, so negative amounts stay numbers in Excel."""
    s = str(value if value is not None else "")
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r") and not _PLAIN_NUMBER.match(s):
        return f"'{s}"
    return s


def next_sequence_number(db: Session, name: str, start_at: int = 1000) -> int:
    """Atomically increment and return a unique sequence value (safe across concurrent sessions)."""
    q = db.query(SequenceCounter).filter(SequenceCounter.name == name)
    if not IS_SQLITE:
        q = q.with_for_update()
    seq = q.first()
    if not seq:
        seq = SequenceCounter(name=name, current_value=start_at)
        db.add(seq)
        db.flush()
    seq.current_value += 1
    db.flush()
    return seq.current_value


def get_settings_dict(db: Session) -> dict[str, str]:
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows}


MEDICINE_EDITABLE = ("name_en", "name_ar", "brand_name", "active_ingredient", "barcode", "category", "manufacturer", "dosage_form",
                     "strength", "package_size", "purchase_price", "selling_price", "min_stock", "storage_requirements", "image_url",
                     "requires_prescription", "controlled_class", "strips_per_box", "tablets_per_strip", "is_active")


def medicine_etag(med: Medicine) -> str:
    from app.core.concurrency import make_etag
    return make_etag(med, MEDICINE_EDITABLE)


def _near_expiry_days(med: Medicine) -> int:
    """The owner's near_expiry_days setting (default 60). Read once per database session, so a list of
    medicines costs one query and the flag agrees with the expiry alerts and reports."""
    try:
        sess = object_session(med)
    except Exception:  # a plain object that is not a database row (tests, previews)
        sess = None
    if sess is None:
        return 60
    cached = sess.info.get("near_expiry_days")
    if cached is not None:
        return cached
    row = sess.query(SystemSetting).filter(SystemSetting.key == "near_expiry_days").first()
    try:
        days = max(1, int(float(row.value))) if row and row.value not in (None, "") else 60
    except (ValueError, OverflowError):
        days = 60
    sess.info["near_expiry_days"] = days
    return days


def _medicine_batches(med: Medicine, branch_id: Optional[int], today):
    """The medicine's batches (all of them, or one branch's) and the sellable ones, earliest expiry first."""
    all_batches = med.batches or []
    if branch_id:
        batches = [b for b in all_batches if b.branch_id == branch_id]
    else:
        batches = list(all_batches)

    # a batch's stock is its boxes PLUS the loose tablets of an opened one (same rule as
    # available_tablets below): loose-only batches are sellable through FEFO and count here
    sellable_batches = [
        b for b in batches
        if b.status == "active" and (b.quantity > 0 or (b.loose_units or 0) > 0) and b.expiry_date > today
    ]
    sellable_batches.sort(key=lambda b: b.expiry_date)
    return batches, sellable_batches


def _medicine_stock(batches, sellable_batches, med: Medicine, today) -> dict:
    """Whole-tablet stock figures (no float): expired boxes, sellable tablets, the box floor and the low-stock flag.
    The box count floors the tablet total, and low stock compares tablets to tablets so a boundary like 2.5 boxes
    against a minimum of 2 is exact."""
    tpb = tablets_per_box(med)
    expired_qty = sum(
        b.quantity for b in batches if b.quantity > 0 and (b.expiry_date <= today or b.status == "expired")
    )
    available_tablets = sum(b.quantity * tpb + (b.loose_units or 0) for b in sellable_batches)
    return {
        "tablets_per_box": tpb,
        "expired_quantity": expired_qty,
        "available_tablets": available_tablets,
        "available_quantity": available_tablets // tpb,
        "is_low_stock": available_tablets <= med.min_stock * tpb,
    }


def _margin_percent(med: Medicine) -> float:
    """Selling price against purchase price, one decimal; 0 when the medicine has no selling price."""
    if med.selling_price > 0:
        return float(
            ((D(med.selling_price) - D(med.purchase_price)) / D(med.selling_price) * Decimal("100")).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
        )
    return 0.0


def _batch_view(batch, med: Medicine, today) -> dict:
    """One batch as the medicine screen shows it."""
    return {
        "id": batch.id,
        "branch_id": batch.branch_id,
        "branch_name_en": batch.branch.name_en if batch.branch else "",
        "branch_name_ar": batch.branch.name_ar if batch.branch else "",
        "batch_number": batch.batch_number,
        "manufacture_date": batch.manufacture_date.isoformat() if batch.manufacture_date else None,
        "expiry_date": batch.expiry_date.isoformat(),
        "quantity": batch.quantity,
        "initial_quantity": batch.initial_quantity,
        "purchase_price": batch.purchase_price,
        "selling_price": batch.selling_price if batch.selling_price is not None else med.selling_price,
        "status": "expired" if batch.expiry_date <= today and batch.status == "active" else batch.status,
        "days_left": (batch.expiry_date - today).days,
    }


def serialize_medicine(med: Medicine, branch_id: Optional[int] = None) -> dict:
    today = clock.today()
    batches, sellable_batches = _medicine_batches(med, branch_id, today)
    stock = _medicine_stock(batches, sellable_batches, med, today)

    nearest_expiry = sellable_batches[0].expiry_date.isoformat() if sellable_batches else None
    nearest_batch_no = sellable_batches[0].batch_number if sellable_batches else None

    near_expiry_days = _near_expiry_days(med)
    days_to_expiry = (sellable_batches[0].expiry_date - today).days if sellable_batches else None

    return {
        "id": med.id,
        "etag": medicine_etag(med),
        "name_en": med.name_en,
        "name_ar": med.name_ar,
        "brand_name": med.brand_name,
        "active_ingredient": med.active_ingredient,
        "barcode": med.barcode,
        "category": med.category,
        "manufacturer": med.manufacturer,
        "dosage_form": med.dosage_form,
        "strength": med.strength,
        "package_size": med.package_size,
        "purchase_price": med.purchase_price,
        "selling_price": med.selling_price,
        # official public price from the price list; None until a list was loaded (the screen shows a dash)
        "official_price": med.official_price,
        "margin_percent": _margin_percent(med),
        "min_stock": med.min_stock,
        "storage_requirements": med.storage_requirements,
        "image_url": med.image_url,
        "strips_per_box": med.strips_per_box or 1,
        "tablets_per_strip": med.tablets_per_strip or 1,
        "available_tablets": stock["available_tablets"],
        "requires_prescription": med.requires_prescription,
        "controlled_class": med.controlled_class or "",
        "is_active": med.is_active,
        "available_quantity": stock["available_quantity"],
        "expired_quantity": stock["expired_quantity"],
        "is_low_stock": stock["is_low_stock"],
        "nearest_expiry": nearest_expiry,
        "nearest_batch_number": nearest_batch_no,
        "days_to_expiry": days_to_expiry,
        "is_near_expiry": days_to_expiry is not None and days_to_expiry <= near_expiry_days,
        "batches": [_batch_view(b, med, today) for b in sorted(batches, key=lambda x: x.expiry_date)],
    }




def strip_medicine_cost(item: dict) -> dict:
    """Remove purchase price and margin (also on each batch) from a serialized medicine, in place."""
    item.pop("purchase_price", None)
    item.pop("margin_percent", None)
    for b in item.get("batches", []):
        b.pop("purchase_price", None)
    return item


def tablets_per_box(med) -> int:
    return max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)


def ledger_row(med, boxes: int) -> dict:
    """quantity_change and units_per_box for a stock movement that counted whole boxes: the ledger counts tablets."""
    upb = tablets_per_box(med) if med is not None else 1
    return {"quantity_change": boxes * upb, "units_per_box": upb}


def unit_size(med, unit: str) -> int:
    """How many tablets one selling unit holds. Raises ValueError for a unit this medicine cannot be sold in."""
    return _size_in_tablets(unit, tablets_per_box(med), max(1, med.tablets_per_strip or 1))


def _size_in_tablets(unit: str, tpb: int, tps: int) -> int:
    """The unit_size rule stated on the two pack numbers, so a sale line's own pack can be used instead of the
    medicine's current one."""
    if unit == "box":
        return tpb
    if unit == "strip":
        if tpb <= tps:  # a box of one strip is not sold by strip
            raise ValueError("This medicine is not sold by strip.")
        return tps
    if unit == "tablet":
        if tpb <= 1:
            raise ValueError("This medicine is not sold by tablet.")
        return 1
    raise ValueError("Unknown unit.")


def unit_cost_share(line_cost, line_unit: str, med, unit: str, line=None):
    """What one returned unit costs against a line that was sold in `line_unit`.

    A line sold by the box carries the box cost, so strips or tablets handed back off it are a fraction of that
    box, never a whole box. A line sold by the tablet already carries the per-tablet cost. The fraction is taken
    on the pack the line was sold under when the caller passes the sale line: a pack correction made after the
    sale must not move the cost the shop takes off. A line from before migration 0066 records no pack, so it
    falls back to the medicine's pack, the only answer an old row leaves. An unknown unit keeps the line's own
    cost, which is what the code did before."""
    base = line_unit or "box"
    want = unit or base
    tpb = int(getattr(line, "tablets_per_box", 0) or 0)
    tps = int(getattr(line, "tablets_per_strip", 0) or 0)
    if (tpb <= 0 or tps <= 0) and med is not None:
        tpb, tps = tablets_per_box(med), max(1, med.tablets_per_strip or 1)
    if tpb <= 0 or tps <= 0:
        return D(line_cost)
    try:
        line_size = _size_in_tablets(base, tpb, tps)
        unit_s = _size_in_tablets(want, tpb, tps)
    except ValueError:
        return D(line_cost)
    if not line_size or line_size == unit_s:
        return D(line_cost)
    return D(line_cost) * D(unit_s) / D(line_size)


def allocate_fefo_tablets(
    db: Session, med, branch_id: int, tablets_needed: int
) -> List[Tuple[MedicineBatch, int]]:
    """FEFO allocation in tablets. Opened boxes (loose tablets) are used first inside each batch."""
    today = clock.today()
    tpb = tablets_per_box(med)
    q = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.medicine_id == med.id,
            MedicineBatch.branch_id == branch_id,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
        )
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if not IS_SQLITE:
        # populate_existing: the sale already loaded these batch rows (stock check) before the lock; without it the
        # ORM keeps the stale quantity and deduct_tablets writes it back, losing other terminals' sales.
        q = q.with_for_update().populate_existing()
    batches = [b for b in q.all() if b.quantity > 0 or (b.loose_units or 0) > 0]
    total = sum(b.quantity * tpb + (b.loose_units or 0) for b in batches)
    if total < tablets_needed:
        raise ValueError(
            f"Insufficient non-expired stock (requested {tablets_needed} tablets, available {total}). Expired batches are blocked."
        )
    out: List[Tuple[MedicineBatch, int]] = []
    remaining = tablets_needed
    for b in batches:
        if remaining <= 0:
            break
        take = min(b.quantity * tpb + (b.loose_units or 0), remaining)
        out.append((b, take))
        remaining -= take
    return out


def _loose_total(batch: MedicineBatch, tpb: int) -> int:
    return (batch.quantity or 0) * tpb + (batch.loose_units or 0)


def _adjust_loose(db: Optional[Session], batch: MedicineBatch, delta_tablets: int, tpb: int, *, at_least: Optional[int] = None) -> None:
    """Move a batch's stock by `delta_tablets` against the row's own current value, never against an earlier read.

    One invoice can touch the same batch twice: the same medicine sold as a box and as strips lands on the
    same row, and the box line deducts with its own conditional UPDATE. An ORM write of an absolute quantity
    computed before that UPDATE puts the box back at flush time, so the shelf keeps stock it sold. With a
    session the row is read again, the arithmetic stays in whole tablets, and the UPDATE only lands on the
    quantities it read (compare-and-swap); `at_least` refuses a deduction that the row can no longer cover,
    so the losing terminal is turned away instead of driving stock negative."""
    state = inspect(batch)
    if db is None or state.pending or batch.id is None:  # no row yet (a lot created in this transaction)
        total = _loose_total(batch, tpb) + delta_tablets
        if total < 0:
            raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
        batch.quantity = total // tpb
        batch.loose_units = total % tpb
        return
    row = db.execute(
        select(MedicineBatch.quantity, MedicineBatch.loose_units).where(MedicineBatch.id == batch.id)
    ).first()
    if row is None:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    boxes, loose = row[0] or 0, row[1] or 0
    total = boxes * tpb + loose + delta_tablets
    if total < 0 or (at_least is not None and boxes * tpb + loose < at_least):
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    res = db.execute(
        update(MedicineBatch)
        .where(
            MedicineBatch.id == batch.id,
            MedicineBatch.quantity == boxes,
            func.coalesce(MedicineBatch.loose_units, 0) == loose,
        )
        .values(quantity=total // tpb, loose_units=total % tpb)
    )
    if res.rowcount != 1:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")
    db.expire(batch, ["quantity", "loose_units"])


def deduct_tablets(batch: MedicineBatch, tablets: int, tpb: int, db: Optional[Session] = None) -> None:
    """Take `tablets` off the batch. Atomic when a session is given, so it composes with a box deduction."""
    _adjust_loose(db, batch, -tablets, tpb, at_least=tablets)


def restore_tablets(batch: MedicineBatch, tablets: int, tpb: int, db: Optional[Session] = None) -> None:
    """Put `tablets` back into the batch, atomically when a session is given."""
    _adjust_loose(db, batch, tablets, tpb)


def allocate_fefo_batches(
    db: Session, medicine_id: int, branch_id: int, qty_needed: int
) -> List[Tuple[MedicineBatch, int]]:
    """Allocate stock strictly from non-expired active batches ordered by earliest expiry (FEFO)."""
    today = clock.today()
    q = (
        db.query(MedicineBatch)
        .filter(
            MedicineBatch.medicine_id == medicine_id,
            MedicineBatch.branch_id == branch_id,
            MedicineBatch.status == "active",
            MedicineBatch.quantity > 0,
            MedicineBatch.expiry_date > today,
        )
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
    )
    if not IS_SQLITE:
        q = q.with_for_update().populate_existing()  # fresh quantities after the lock (see allocate_fefo_tablets)
    batches = q.all()

    total_available = sum(b.quantity for b in batches)
    if total_available < qty_needed:
        raise ValueError(
            f"Insufficient non-expired stock (requested {qty_needed}, available {total_available}). Expired batches are blocked."
        )

    allocations: List[Tuple[MedicineBatch, int]] = []
    remaining = qty_needed
    for batch in batches:
        if remaining <= 0:
            break
        take = min(batch.quantity, remaining)
        allocations.append((batch, take))
        remaining -= take
    return allocations


def atomic_deduct_batch(db: Session, batch_id: int, qty: int) -> None:
    """Atomic conditional stock deduction preventing negative quantities even under contention."""
    today = clock.today()
    res = db.execute(
        update(MedicineBatch)
        .where(
            MedicineBatch.id == batch_id,
            MedicineBatch.status == "active",
            MedicineBatch.expiry_date > today,
            MedicineBatch.quantity >= qty,
        )
        .values(quantity=MedicineBatch.quantity - qty)
    )
    if res.rowcount != 1:
        raise ValueError("Concurrent stock change detected: insufficient non-expired batch quantity.")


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
            _FONT_READY = True
        except Exception:
            _FONT_READY = False
    return _FONT_READY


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
    doc.build(elements)
    return buf.getvalue()


_UNIT_WORDS = {"box": ("box", "boxes"), "strip": ("strip", "strips"), "tablet": ("tablet", "tablets")}


def unit_qty(quantity, unit) -> str:
    """The count with its unit spelled out: "5" alone cannot say 5 boxes of 20 or 5 strips of 10."""
    one, many = _UNIT_WORDS.get((unit or "box").strip().lower(), (unit or "box", unit or "box"))
    return f"{quantity} {one if quantity == 1 else many}"


def _sale_receipt_rows(sale) -> List[List[str]]:
    """The receipt's table rows (the PDF builder and the tests share them)."""
    rows = [
        [
            it.medicine_name_en,
            it.batch_number or "-",
            unit_qty(it.quantity, getattr(it, "unit", None)),
            f"{it.unit_price:.2f}",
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


def build_sale_receipt_pdf(sale: Sale, settings: dict[str, str]) -> bytes:
    pharmacy_name = settings.get("pharmacy_name_en", "PharmaCore Pharmacy")
    headers = ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"]
    rows = _sale_receipt_rows(sale)
    subtitle = (
        f"Invoice: {sale.invoice_number} | Date: {sale.created_at.strftime('%Y-%m-%d %H:%M')} | "
        f"Payment: {payment_label(sale)} | Status: {sale.status.upper()}"
    )
    return build_pdf_report(f"{pharmacy_name} — Sales Receipt", subtitle, headers, rows)


def _as_number(x):
    """'1234.50' -> Decimal-exact float so Excel can sum it. Anything else stays text.
    A leading plus is still a number ('+5.69' is a signed figure, e.g. the attendance rota difference): refusing it left
    one column numeric for some rows and text for others, so summing the column in Excel silently dropped the positives.
    Strings with a leading zero ('0100...', '00123') stay text even outside text_cols: they are
    codes (phones, barcodes), not quantities, and converting them would drop digits (issue #182)."""
    if isinstance(x, str):
        s = x.strip()
        if re.fullmatch(r"[+-]?\d+(\.\d+)?", s):
            int_part = s.lstrip("+-").split(".", 1)[0]
            if len(int_part) > 1 and int_part.startswith("0"):
                return x
            # a leading plus on a plain integer is a code, not a quantity: '+201001234567' is an international phone
            # number and turning it into a float would drop the plus and the digits behind Excel's 15-digit limit
            if s.startswith("+") and "." not in s:
                return x
            return float(Decimal(s))
    return x


def _excel_header(ws, headers: List[str]) -> None:
    """The teal header row, centred and bold, with the sheet frozen under it."""
    header_fill = PatternFill(start_color="0F766E", end_color="0F766E", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")
    ws.freeze_panes = "A2"


def _excel_rows(ws, rows: List[List], text_cols: List[int]) -> None:
    """The data rows: numbers become numbers so Excel can sum them, text columns and codes stay text."""
    for r in rows:
        out = []
        for i, x in enumerate(r):
            if isinstance(x, str):
                num = _as_number(x) if i not in text_cols else x
                # a lone '-' is the 'nothing here' placeholder; it is not a formula, and quoting it showed a stray apostrophe in Excel
                x = num if not isinstance(num, str) else (x if x.strip() == "-" else sanitize_csv_cell(x))
            out.append(x)
        ws.append(out)


def _excel_money_columns(ws, money_cols: List[int]) -> None:
    """#,##0.00 on the money columns, numbers only."""
    for i in money_cols:
        for row in ws.iter_rows(min_row=2, min_col=i + 1, max_col=i + 1):
            for c in row:
                if isinstance(c.value, (int, float)):
                    c.number_format = "#,##0.00"


def _excel_autosize(ws) -> None:
    """Column widths from the widest cell, capped at 40 characters."""
    for col in ws.columns:
        max_len = max((len(str(c.value or "")) for c in col), default=10)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 40)


def build_excel_report(
    sheet_name: str,
    headers: List[str],
    rows: List[List],
    lang: str = "en",
    money_cols: Optional[List[int]] = None,
    text_cols: Optional[List[int]] = None,
) -> bytes:
    """money_cols are formatted #,##0.00. text_cols (barcodes, batch numbers, invoice numbers) stay text."""
    money_cols = money_cols or []
    text_cols = text_cols or []
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    if lang == "ar":
        ws.sheet_view.rightToLeft = True
    _excel_header(ws, headers)
    _excel_rows(ws, rows, text_cols)
    _excel_money_columns(ws, money_cols)
    _excel_autosize(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


