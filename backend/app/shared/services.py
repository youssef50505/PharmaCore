import io
import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import List, Optional, Tuple
from sqlalchemy import and_, case, func, inspect, or_, select, update
from sqlalchemy.orm import Session, object_session
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment

from app.core import clock
from app.core.database import IS_SQLITE
from app.models import Medicine, MedicineBatch, SequenceCounter, SystemSetting

from app.shared.pack_cost import batch_stock_cost, pack_from_columns
from app.shared.pdf import (  # noqa: F401  re-exported: existing imports keep using app.shared.services
    seller_block,
    seller_identity_rows,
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
    receipt_copy_line,
    receipt_refund_line,
    build_sale_receipt_pdf,
    receipt_identity_rows,
    receipt_qr_drawing,
    shop_tax_number,
    shop_identity_extra,
    _FONT_DIR,
    _UNIT_WORDS,
)

from app.shared.values import (  # noqa: F401  re-exported: every module imports these from app.shared.services
    MAX_TERMS_DAYS,
    TWOPLACES,
    D,
    allocate_money,
    digits_ar,
    money_ar,
    money_float,
    money_for_column,
    money_round,
    payment_terms_days,
    refund_tax_share_amount,
    sanitize_csv_cell,
)

from app.shared.stock import (  # noqa: F401  re-exported: callers import these from app.shared.services
    allocate_fefo_batches,
    allocate_fefo_tablets,
    atomic_deduct_batch,
    deduct_tablets,
    ledger_row,
    ledger_tablets,
    restore_tablets,
    tablets_per_box,
    unit_cost_share,
    unit_size,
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
    settings = {r.key: r.value for r in rows}
    # `batch_price` is no longer a policy the shop can choose (#2347). A database that still carries it is read as
    # the medicine's own price here, at the one place every reader goes through, so no screen can offer the choice
    # while the till keeps charging a lot price behind it.
    if settings.get("pricing_policy") == "batch_price":
        settings["pricing_policy"] = "default_price"
    return settings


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
        "is_low_stock": is_low_stock(med, available_tablets, has_batches=bool(batches)),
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
        "barcode_kind": getattr(med, "barcode_kind", "printed"),
        "category": med.category,
        "manufacturer": med.manufacturer,
        "dosage_form": med.dosage_form,
        "strength": med.strength,
        "package_size": med.package_size,
        "purchase_price": med.purchase_price,
        "selling_price": med.selling_price,
        # the till prices a cart line by line, so the treatment has to travel with the medicine: an exempt line
        # carries none of the shop rate, and the till cannot know that from the price alone (#2163)
        "tax_treatment": med.tax_treatment or "shop",
        "tax_reason_code": med.tax_reason_code or "shop_default",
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


def stock_qty_label(tablets: int, per_box: int, lang: str = "en") -> str:
    """A stock count in the unit the low-stock rule counts, said the way the page says it.

    The rule compares whole tablets, so a lot left as the loose tablets of an opened box is low; flooring that to whole
    boxes printed "(0)" and read as out of stock. Whole boxes first, then the loose tablets, and only the part that
    exists: "4 boxes", "5 tablets", "2 boxes, 5 tablets". The notification, the bell and the page then cannot disagree
    about the same medicine.
    """
    per_box = max(1, int(per_box or 1))
    tablets = max(0, int(tablets or 0))
    boxes, loose = divmod(tablets, per_box)
    if lang == "ar":
        parts = []
        if boxes:
            parts.append(count_ar(boxes, "علبة", "علبتين", "علب", "علبة"))
        if loose:
            parts.append(count_ar(loose, "قرص", "قرصين", "أقراص", "قرص"))
        return " و".join(parts) if parts else count_ar(0, "علبة", "علبتين", "علب", "علبة")
    parts = []
    if boxes:
        parts.append(count_en(boxes, "box", "boxes"))
    if loose:
        parts.append(count_en(loose, "tablet", "tablets"))
    return ", ".join(parts) if parts else "0 boxes"


def tablets_per_box_expr():
    """tablets_per_box() in SQL: the pack size of a box, 1 when it is unknown, never 0."""
    return case((Medicine.strips_per_box > 1, Medicine.strips_per_box), else_=1) * case(
        (Medicine.tablets_per_strip > 1, Medicine.tablets_per_strip), else_=1)


def inventory_cost_on_hand(db: Session) -> Decimal:
    """What the stock still on the shelves cost: every box at its purchase price, plus the loose tablets of an
    opened box pro rata. The books only let go of 1200 when goods are sold, returned or written off, so every unit
    still on hand is still in 1200 - this is the number account 1200 has to equal, and `reconciliation` prints it
    beside the ledger's own balance.

    One rule, one place: the per-batch figure comes from `batch_stock_cost`, the same function the expiry screen and
    the write-off call (#1939 follow-up), so one shelf cannot be worth two numbers. The batches are summed exactly and
    the total is rounded once: rounding each batch first and adding the remainders put 0.03 in the books where the
    shelf is worth 0.02."""
    rows = (db.query(MedicineBatch.quantity, MedicineBatch.loose_units, MedicineBatch.purchase_price,
                     Medicine.strips_per_box, Medicine.tablets_per_strip)
            .select_from(MedicineBatch)
            .join(Medicine, Medicine.id == MedicineBatch.medicine_id)
            .filter(or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0))
            .all())
    total = sum((batch_stock_cost(qty, loose, pack_from_columns(spb, tps), price)
                 for qty, loose, price, spb, tps in rows), Decimal("0"))
    return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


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


def has_batch_rows_expr(db: Session, branch_id: Optional[int] = None):
    """SQL: this medicine has at least one batch row (ever, in this branch when one is given).

    The #188 decision, as a predicate: a medicine that was never stocked is not low stock. A catalogue import of tens
    of thousands of items must not read as "the whole catalogue is below its minimum", on the bell or on the page. A
    medicine that had stock and is now empty still counts, because batch rows are never hard-deleted.
    """
    q = db.query(MedicineBatch.id).filter(MedicineBatch.medicine_id == Medicine.id)
    if branch_id:
        q = q.filter(MedicineBatch.branch_id == branch_id)
    # correlate only Medicine: an outer query that already joins MedicineBatch would otherwise auto-correlate the
    # EXISTS into nothing ("returned no FROM clauses"), which is exactly the shape the dashboard's low-stock query has
    return q.correlate(Medicine).exists()


def low_stock_expr(sellable, has_rows=None):
    """SQL: sellable tablets at or under min_stock boxes worth, both sides in tablets (no division, no float).

    Pass has_rows (has_batch_rows_expr) to apply the #188 rule too: without it a medicine with no batch row at all
    coalesces to zero tablets and reads as low.
    """
    expr = func.coalesce(sellable.c.tablets, 0) <= Medicine.min_stock * tablets_per_box_expr()
    return expr if has_rows is None else and_(expr, has_rows)


def is_low_stock(med, available_tablets: int, has_batches: bool = True) -> bool:
    """The same comparison in Python, for a medicine whose tablet total is already at hand.

    has_batches carries the #188 rule for callers that know the medicine has no batch row at all: those are never
    low stock, which is what the bell and the catalogue list both answer now.
    """
    if not has_batches:
        return False
    return int(available_tablets or 0) <= int(med.min_stock or 0) * tablets_per_box(med)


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


_ISO_DATE_CELL = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_STAMP_CELL = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?$")


def _excel_date_cells(ws, text_cols: List[int]) -> None:
    """A date column holds real dates, not text that looks like one.

    The owner opens an export to sort and add up. A date written as "2026-12-06" sorts as text, and a sheet sorted by
    a day/month/year string puts 01/12 before 30/11. The cell becomes a date value formatted day/month/year, so it
    sorts and filters as a date and still reads the way the rest of the paper reads.

    A code column is declared text so a leading zero survives, and the date column of a report is often declared text
    for the same reason, so the column list cannot decide this: a cell that is exactly an ISO date or stamp is a date,
    and no invoice number, batch number or barcode is shaped that way.
    """
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if not isinstance(cell.value, str):
                continue
            text = cell.value.strip()
            try:
                if _ISO_DATE_CELL.match(text):
                    cell.value = datetime.strptime(text, "%Y-%m-%d")
                    cell.number_format = "dd/mm/yyyy"
                elif _ISO_STAMP_CELL.match(text):
                    cell.value = datetime.fromisoformat(text.replace("T", " "))
                    cell.number_format = "dd/mm/yyyy hh:mm"
            except ValueError:
                continue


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
    """money_cols are formatted #,##0.00, a date cell becomes a real date, and text_cols (barcodes, batch numbers,
    invoice numbers) stay text."""
    money_cols = money_cols or []
    text_cols = text_cols or []
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]
    if lang == "ar":
        ws.sheet_view.rightToLeft = True
    _excel_header(ws, headers)
    _excel_rows(ws, rows, text_cols)
    _excel_date_cells(ws, text_cols)
    _excel_money_columns(ws, money_cols)
    _excel_autosize(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


