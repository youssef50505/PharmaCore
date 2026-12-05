import io
import re
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Tuple
from sqlalchemy import case, func, inspect, or_, select, update
from sqlalchemy.orm import Session, object_session
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from app.core import clock
from app.core.database import IS_SQLITE
from app.models import Medicine, MedicineBatch, SequenceCounter, SystemSetting

from app.shared.pdf import (  # noqa: F401  re-exported: existing imports keep using app.shared.services
    _resolve_font_dir,
    _register_fonts,
    shape_ar,
    _escape,
    wrap_logical,
    RtlParagraph,
    build_pdf_report,
    unit_qty,
    _sale_receipt_rows,
    _refund_label,
    _return_receipt_rows,
    build_return_receipt_pdf,
    payment_label,
    build_sale_receipt_pdf,
    _FONT_DIR,
    _UNIT_WORDS,
)

from app.shared.values import (  # noqa: F401  re-exported: every module imports these from app.shared.services
    MAX_TERMS_DAYS,
    TWOPLACES,
    D,
    money_float,
    money_round,
    payment_terms_days,
    sanitize_csv_cell,
)
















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
        "is_low_stock": is_low_stock(med, available_tablets),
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


def tablet_cost(price, med) -> float:
    """What one tablet costs when a box costs `price`: the box price divided by the pack."""
    pack = tablets_per_box(med) if med is not None else 1
    return float(round(D(price or 0) / D(pack), 4))


def movement_cost(price_per_box, med) -> dict:
    """The cost fields of a stock movement: the box price it was posted at, its tablet cost, and which basis that is.

    quantity_change is in tablets, so a report multiplies it by unit_cost_per_tablet; keeping the box price beside it
    means the number a purchase was posted at is still readable and the two can never disagree."""
    box = money_float(D(price_per_box or 0))
    return {"unit_cost": box, "unit_cost_per_tablet": tablet_cost(box, med), "cost_basis": "box"}
def count_en(n: int, singular: str, plural: str) -> str:
    """An English counted noun: 1 box, 2 boxes, 0 boxes."""
    return f"{n} {singular if n == 1 else plural}"


def count_ar(n: int, one: str, two: str, few: str, many: str) -> str:
    """An Arabic counted noun with its own forms: 1 علبة, 2 علبتين, 3-10 علب, 11+ علبة."""
    word = one if n == 1 else two if n == 2 else few if 3 <= n <= 10 else many
    return f"{n} {word}"


def tablets_per_box_expr():
    """tablets_per_box() in SQL: the pack size of a box, 1 when it is unknown, never 0."""
    return case((Medicine.strips_per_box > 1, Medicine.strips_per_box), else_=1) * case(
        (Medicine.tablets_per_strip > 1, Medicine.tablets_per_strip), else_=1)


def sellable_tablets(db: Session, branch_id: Optional[int] = None, today=None):
    """Per-medicine sellable stock in whole tablets: boxes x pack PLUS the opened box's loose tablets.

    The one stock rule, as a subquery (medicine_id, tablets) to outerjoin the catalogue on. Batches that are
    expired, disposed or empty of both boxes and loose tablets are not sellable. Callers that compare it to a
    minimum must go through low_stock_expr() / is_low_stock() so the comparison is the same everywhere.
    """
    today = today or clock.today()
    tpb = tablets_per_box_expr()
    q = (
        db.query(
            MedicineBatch.medicine_id.label("medicine_id"),
            func.coalesce(func.sum(MedicineBatch.quantity * tpb + MedicineBatch.loose_units), 0).label("tablets"),
        )
        .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
        .filter(
            MedicineBatch.status == "active",
            or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
            MedicineBatch.expiry_date > today,
        )
    )
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    return q.group_by(MedicineBatch.medicine_id).subquery()


def low_stock_expr(sellable):
    """SQL: sellable tablets at or under min_stock boxes worth, both sides in tablets (no division, no float)."""
    return func.coalesce(sellable.c.tablets, 0) <= Medicine.min_stock * tablets_per_box_expr()


def is_low_stock(med, available_tablets: int) -> bool:
    """The same comparison in Python, for a medicine whose tablet total is already at hand."""
    return int(available_tablets or 0) <= int(med.min_stock or 0) * tablets_per_box(med)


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


