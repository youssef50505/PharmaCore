"""Medicine catalogue rules and persistence (HTTP adapters live in api/medicines_api.py)."""
import base64
import csv
import io
import re
import math
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from datetime import timedelta
from typing import Optional

from sqlalchemy import case, func, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core import clock
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok
from app.core.concurrency import advisory_write_lock
from app.core.database import WRITE_LOCK
from app.core.errors import ApiError
from app.models import Branch, Medicine, MedicineBatch, MedicineImage, MedicinePriceHistory, StockMovement, Supplier, User
from app.models.base import local_now
from app.core.permissions import can_see_cost, has_role
from app.schemas import MAX_MONEY
from app.modules.catalog import price_change_guard
from app.modules.inventory import stock_increase
from app.modules.catalog.importing.normalize import internal_barcode, product_key, normalize_header, parse_decimal
from app.modules.catalog.importing.prices import plan_price_change
from app.modules.catalog.importing.schema import HEADER_ALIASES
from app.schemas.catalog_inventory import MAX_UNITS, BatchCreate, BatchExpiryCorrect, MedicineCreate, MedicineUpdate
from app.shared.search import escape_like, fold_match, normalize_digits, normalize_query, strip_invisible
from app.core.security import log_audit
from app.shared.services import (
    D,
    get_settings_dict,
    ledger_row,
    has_batch_rows_expr,
    low_stock_expr,
    medicine_etag,
    money_float,
    money_round,
    sanitize_csv_cell,
    sellable_tablets,
    serialize_medicine,
    strip_medicine_cost,
    movement_cost,
    money_for_column,
)

# the four decimals a Price column carries (app.models.base), so a review line reads like the row it describes
PRICE_PLACES = Decimal("0.0001")

# movement types that take stock out of a batch. quantity_change is signed, so a negative row is already outgoing;
# the names are listed too because a type that means "gone" must not become correctable through a sign mistake.

MEDICINES_DEFAULT_LIMIT = 100
MEDICINES_MAX_LIMIT = 500
MAX_IMAGE_BYTES = 100 * 1024
MAX_CSV_IMPORT_BYTES = 5 * 1024 * 1024


def _for_viewer(user: User, items: list) -> list:
    """Serialized medicines as this user may see them: no cost for assistants and cashiers."""
    return items if can_see_cost(user) else [strip_medicine_cost(i) for i in items]


def list_medicines(
    db: Session,
    current_user: User,
    search: str = "",
    category: str = "",
    dosage_form: str = "",
    branch_id: Optional[int] = None,
    include_inactive: bool = False,
    low_stock_only: bool = False,
    limit: int = MEDICINES_DEFAULT_LIMIT,
    offset: int = 0,
    view: str = "full",
) -> tuple[list, int]:
    """Return one stable page of medicines and the total number of matches.

    `view="pos"` leaves the per-batch list out of every row: the selling screen never reads it (it sells a
    medicine, the server picks the batch), and it is 29% of the payload - about 1.7 MB over a 5,000-item
    catalogue that the till downloads before its first scan. Stock figures still come from the batches, so
    they are loaded and computed exactly as before; only the array is dropped from the answer. The returns
    screen asks for its own rows with the default view, so it still receives them.
    """
    q = db.query(Medicine)
    if not include_inactive:
        q = q.filter(Medicine.is_active == True)
    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        q = q.filter(
            or_(
                Medicine.name_en.ilike(like, escape="\\"),
                fold_match(Medicine.name_ar, term),
                Medicine.brand_name.ilike(like, escape="\\"),
                fold_match(Medicine.brand_name, term),
                Medicine.active_ingredient.ilike(like, escape="\\"),
                Medicine.barcode.ilike(like, escape="\\"),
            )
        )
    if category:
        q = q.filter(Medicine.category == category)
    if dosage_form:
        q = q.filter(Medicine.dosage_form == dosage_form)

    load_batches = selectinload(Medicine.batches).joinedload(MedicineBatch.branch)
    if low_stock_only:
        # The shared low-stock rule (sellable tablets <= min_stock worth of tablets), decided in SQL so that
        # only the requested page is loaded and serialized instead of the whole catalogue. Loose tablets of
        # opened boxes count, and whole tablets on both sides means no division can flip a boundary.
        sellable = sellable_tablets(db, branch_id)
        q = (
            q.outerjoin(sellable, sellable.c.medicine_id == Medicine.id)
            # the bell's rule too (#188): a medicine with no batch rows is not low stock, or an imported catalogue
            # would come back as "everything is below its minimum"
            .filter(low_stock_expr(sellable, has_batch_rows_expr(db, branch_id)))
        )
    ordered = q.order_by(Medicine.name_en.asc(), Medicine.id.asc())
    rows = ordered.options(load_batches).limit(limit).offset(offset).all()
    # a short first page already IS the whole result set: the total is its length and the
    # second full scan for COUNT(*) can be skipped (search filters make that scan expensive)
    total = len(rows) if offset == 0 and len(rows) < limit else q.order_by(None).count()
    page = [serialize_medicine(m, branch_id) for m in rows]
    if view == "pos":
        for row in page:
            row.pop("batches", None)
    return _for_viewer(current_user, page), total


def get_medicine(db: Session, current_user: User, medicine_id: int, branch_id: Optional[int] = None) -> dict:
    """One medicine by id in the shape the list returns, or 404.

    The detail page needs one row; without this route it had to scan the list for it, and the path answered
    405 ("verb not allowed") for an id that simply does not exist. Cost is stripped for a viewer who may not
    see it, exactly as in the list.
    """
    m = (
        db.query(Medicine)
        .options(selectinload(Medicine.batches).joinedload(MedicineBatch.branch))
        .filter(Medicine.id == medicine_id)
        .first()
    )
    if not m:
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    return _for_viewer(current_user, [serialize_medicine(m, branch_id)])[0]


def get_medicine_image(db: Session, medicine_id: int) -> tuple[bytes, str]:
    row = db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).first()
    if not row:
        raise ApiError(404, "medicine_image_not_found", "No image.")
    header, _, encoded = row.data_url.partition(",")
    mime = header.split(";")[0].replace("data:", "") or "image/jpeg"
    try:
        content = base64.b64decode(encoded)
    except Exception as exc:
        raise ApiError(400, "medicine_image_invalid", "Invalid image data.") from exc
    return content, mime


def set_medicine_image(db: Session, current_user: User, medicine_id: int, payload: dict) -> dict:
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    data_url = str(payload.get("data_url") or "")
    if not data_url.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")):
        raise ApiError(400, "medicine_image_type_invalid", "Image must be JPEG, PNG or WebP.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except Exception as exc:
        raise ApiError(400, "medicine_image_invalid", "Invalid image data.") from exc
    if len(raw) > MAX_IMAGE_BYTES:
        raise ApiError(400, "medicine_image_too_large", "Image is larger than 100 KB after resizing.")
    row = db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).first()
    if row:
        row.data_url = data_url
    else:
        db.add(MedicineImage(medicine_id=medicine_id, data_url=data_url))
    med.image_url = f"/api/medicines/{medicine_id}/image?v={int(clock.now().timestamp())}"
    log_audit(db, "MEDICINE_IMAGE_SET", "medicine", str(medicine_id), "Box photo updated", user=current_user)
    db.commit()
    return {"image_url": med.image_url}


def delete_medicine_image(db: Session, current_user: User, medicine_id: int) -> dict:
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).delete()
    med.image_url = ""
    log_audit(db, "MEDICINE_IMAGE_REMOVED", "medicine", str(medicine_id), "Box photo removed", user=current_user)
    db.commit()
    return {"image_url": ""}


def lookup_medicine_by_barcode(db: Session, current_user: User, barcode: str, branch_id: Optional[int] = None) -> dict:
    med = (
        db.query(Medicine)
        .options(joinedload(Medicine.batches).joinedload(MedicineBatch.branch))
        # Scanners send ASCII digits; a typed or pasted barcode may carry Arabic-Indic digits.
        # Inactive rows stay hidden, same as the medicines list and the parse-gs1 matcher: a scan
        # must not surface a medicine the catalogue has retired.
        # A carton scan (GTIN-14) or a UPC-A/EAN-13 pair is the same GTIN as the stored code: the duplicate guard
        # already treats them as one barcode, so the scan must find it too. Rows are unique per GTIN, so .first() is safe.
        .filter(Medicine.barcode.in_(_barcode_forms(normalize_digits(barcode).strip())), Medicine.is_active == True)  # noqa: E712
        .order_by(Medicine.barcode != normalize_digits(barcode).strip(), Medicine.id)  # an exact code wins over a padded form
        .first()
    )
    if not med:
        raise ApiError(404, "medicine_barcode_not_found", "No medicine found matching this barcode.")
    return _for_viewer(current_user, [serialize_medicine(med, branch_id)])[0]


def _csv_cost_columns(show_cost: bool, row: list) -> list:
    """The catalog CSV has the purchase price in column 11 (index 10); viewers without cost get no such column."""
    return row if show_cost else row[:10] + row[11:]


def export_medicines_csv(db: Session, current_user: User) -> bytes:
    meds = db.query(Medicine).order_by(Medicine.id.asc()).all()  # batches are not exported: no join needed
    buf = io.StringIO()
    writer = csv.writer(buf)
    show_cost = can_see_cost(current_user)
    writer.writerow(
        _csv_cost_columns(show_cost, [
            "barcode", "name_en", "name_ar", "brand_name", "active_ingredient", "category",
            "manufacturer", "dosage_form", "strength", "package_size", "purchase_price",
            "selling_price", "min_stock", "requires_prescription", "storage_requirements",
        ])
    )
    for med in meds:
        writer.writerow(
            _csv_cost_columns(show_cost, [
                sanitize_csv_cell(med.barcode),
                sanitize_csv_cell(med.name_en),
                sanitize_csv_cell(med.name_ar),
                sanitize_csv_cell(med.brand_name),
                sanitize_csv_cell(med.active_ingredient),
                sanitize_csv_cell(med.category),
                sanitize_csv_cell(med.manufacturer),
                sanitize_csv_cell(med.dosage_form),
                sanitize_csv_cell(med.strength),
                sanitize_csv_cell(med.package_size),
                med.purchase_price,
                med.selling_price,
                med.min_stock,
                med.requires_prescription,
                sanitize_csv_cell(med.storage_requirements),
            ])
        )
    return buf.getvalue().encode("utf-8-sig")


def _unsanitize_csv_cell(value: str) -> str:
    """Undo sanitize_csv_cell: the export prefixes a name that starts with = + - @ with a quote, so a file
    exported and imported again must not keep that quote as part of the name."""
    return value[1:] if len(value) > 1 and value[0] == "'" and value[1] in "=+-@" else value


def ensure_csv_import_size(size: int) -> None:
    if size > MAX_CSV_IMPORT_BYTES:
        raise ApiError(400, "csv_too_large", "CSV file exceeds 5 MB limit.")


def import_medicines_csv(db: Session, current_user: User, data: bytes, add_stock_to_existing: bool = False) -> dict:
    with advisory_write_lock(db, MEDICINES_WRITE_LOCK_KEY):
        return _import_medicines_csv_locked(db, current_user, data, add_stock_to_existing)


# Optional opening-stock columns of the CSV (English header or Arabic header).
_CSV_STOCK_HEADERS = {
    "quantity": ("quantity", "الكمية", "الكمية الافتتاحية"),
    "expiry_date": ("expiry_date", "expiry", "تاريخ الصلاحية", "الصلاحية"),
    "batch_number": ("batch_number", "batch", "رقم التشغيلة", "التشغيلة"),
}


def _csv_stock_cell(row: dict, key: str) -> str:
    for h in _CSV_STOCK_HEADERS[key]:
        if h in row and (row[h] or "").strip():
            return (row[h] or "").strip()
    return ""


def _csv_stock_lot(row: dict, idx: int):
    """(quantity, expiry, batch_number) of a CSV row, or None when the row has no quantity. A quantity without an
    expiry date is an error: there is no silent default date."""
    from app.modules.catalog.importing.validation import parse_date
    q_raw = normalize_digits(_csv_stock_cell(row, "quantity"))
    if not q_raw:
        return None
    try:
        qty = int(q_raw)
    except ValueError as exc:
        raise ApiError(400, "csv_quantity_invalid",
                       f"Row {idx}: quantity '{q_raw}' is not a whole number. / السطر {idx}: الكمية '{q_raw}' ليست رقمًا صحيحًا.") from exc
    if qty < 0 or qty > MAX_UNITS:
        raise ApiError(400, "csv_quantity_invalid",
                       f"Row {idx}: quantity must be between 0 and {MAX_UNITS}. / السطر {idx}: الكمية يجب أن تكون بين 0 و {MAX_UNITS}.")
    if qty == 0:
        return None
    e_raw = _csv_stock_cell(row, "expiry_date")
    if not e_raw:
        raise ApiError(400, "csv_expiry_missing",
                       f"Row {idx}: quantity {qty} needs an expiry date (expiry_date column). Nothing was imported. / "
                       f"السطر {idx}: الكمية {qty} تحتاج تاريخ صلاحية (عمود expiry_date). لم يتم استيراد أي شيء.")
    expiry = parse_date(e_raw)
    if expiry is None:
        raise ApiError(400, "csv_expiry_invalid",
                       f"Row {idx}: expiry date '{e_raw}' is not a date (use YYYY-MM-DD or DD/MM/YYYY). / "
                       f"السطر {idx}: تاريخ الصلاحية '{e_raw}' غير صالح (استخدم YYYY-MM-DD أو DD/MM/YYYY).")
    batch = _csv_stock_cell(row, "batch_number")
    if len(batch) > 80:
        raise ApiError(400, "csv_numeric_invalid", f"Row {idx}: batch number is over 80 characters. / السطر {idx}: رقم التشغيلة أطول من 80 حرفًا.")
    if not batch:
        # the lot printed on the pack, never one this file makes up: a recall looks stock up by that number (#1462)
        raise ApiError(400, "csv_batch_missing",
                       f"Row {idx}: quantity {qty} needs a batch number (batch_number column). Nothing was imported. / "
                       f"السطر {idx}: الكمية {qty} تحتاج رقم تشغيلة (عمود batch_number). لم يتم استيراد أي شيء.")
    return qty, expiry, batch


_PACK_FIELDS = ("strips_per_box", "tablets_per_strip")
_PACK_LIMITS = {"strips_per_box": (1, 100), "tablets_per_strip": (1, 1000)}


def _canonical_headers(fieldnames) -> dict:
    """canonical field -> the header the file actually used.

    The spellings come from the catalogue importer's own alias table (`importing/schema.py`), not from a second list
    here: a file that says "strips" or "عدد الشرائط" is the same column, and one table keeps the two importers
    agreeing. Only the first spelling that matches wins, so a file with two aliases of one field still maps once.
    """
    by_key: dict[str, str] = {}
    for canonical, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            by_key.setdefault(normalize_header(alias), canonical)
    resolved: dict[str, str] = {}
    for raw in fieldnames or []:
        header = (raw or "").strip()
        canonical = by_key.get(normalize_header(header))
        if canonical and canonical not in resolved:
            resolved[canonical] = header
    return resolved


def _ignored_headers(fieldnames) -> list:
    """The columns in the file the quick import does not read, by the name the file used.

    A column nobody reads used to disappear in silence: a pharmacist uploaded a file whose only price column was
    `official_price`, the answer said `updated: 1`, and no price moved (#2349). The catalogue importer has reported
    these as `columns_ignored` since it was written; this path uses the same name for the same fact, and only that
    name. A column the quick import does read under another spelling is not ignored, so the list stays honest.
    """
    by_key = {normalize_header(alias): canonical
              for canonical, aliases in HEADER_ALIASES.items() for alias in aliases}
    stock = {normalize_header(h) for headers in _CSV_STOCK_HEADERS.values() for h in headers}
    ignored, seen = [], set()
    for raw in fieldnames or []:
        header = (raw or "").strip()
        if not header or header in seen:
            continue
        norm = normalize_header(header)
        if norm in stock or by_key.get(norm) in _QUICK_IMPORT_FIELDS:
            continue
        seen.add(header)
        ignored.append(header)
    return ignored


_QUICK_IMPORT_FIELDS = frozenset({"barcode", "name_en", "name_ar", "purchase_price", "selling_price", "min_stock"})


def _pack_locked_by_stock(db: Session, medicine_id: int) -> bool:
    """True when a batch of this medicine still holds tablets - boxes or loose ones.

    The same rule the medicine form applies: the shelf is counted in the medicine's pack as it is today while every
    ledger row keeps the pack it was written with, so re-packing under stock invents a difference nobody moved.
    """
    return db.query(MedicineBatch.id).filter(
        MedicineBatch.medicine_id == medicine_id,
        or_(MedicineBatch.quantity > 0, MedicineBatch.loose_units > 0),
    ).first() is not None


def _read_import_csv(data: bytes) -> tuple[list[dict], dict, list]:
    """(rows, the canonical columns the file provided, the headers nothing reads).

    Each row keeps its own headers and also answers to the canonical name, so a file written as "strips per box"
    or "عدد الشرائط" fills strips_per_box instead of being read as a medicine that cannot be sold by strip.
    """
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ApiError(400, "csv_encoding_invalid", "CSV must be UTF-8 encoded.") from exc

    reader = csv.DictReader(io.StringIO(raw))
    header = {(h or "").strip() for h in (reader.fieldnames or [])}
    resolved = _canonical_headers(reader.fieldnames)
    ignored_headers = _ignored_headers(reader.fieldnames)
    if not {"barcode", "name_en"} <= (header | set(resolved)):
        raise ApiError(400, "csv_columns_missing", "CSV must have the columns barcode and name_en in its first row.")
    rows = []
    for r in reader:
        row = {(k or "").strip(): v for k, v in r.items()}
        for canonical, actual in resolved.items():
            if canonical not in row or not (row.get(canonical) or "").strip():
                row[canonical] = row.get(actual)
        rows.append(row)
    return rows, resolved, ignored_headers


def _pack_values(row: dict, idx: int, existing) -> tuple[int, int]:
    """One row's strips per box and tablets per strip, checked like the create form checks them.

    A column that is missing or blank keeps what the medicine already has (or the form's default of 1/1), and the
    caller reports that; a value that is present but wrong is refused, because a half-read pack silently makes the
    medicine unsellable by strip - the bug this exists to stop.
    """
    out = []
    for field in _PACK_FIELDS:
        raw = normalize_digits((row.get(field) or "").strip())
        if not raw:
            out.append(int(getattr(existing, field, None) or 1) if existing else 1)
            continue
        try:
            value = int(raw)
        except ValueError as exc:
            raise ApiError(400, "csv_numeric_invalid",
                           f"Invalid numeric value in CSV row {idx}: {field} '{raw}' must be a whole number. / "
                           f"قيمة رقمية غير صالحة في صف CSV رقم {idx}: العمود {field} لازم يكون رقم صحيح.") from exc
        low, high = _PACK_LIMITS[field]
        if not low <= value <= high:
            raise ApiError(400, "csv_numeric_invalid",
                           f"Value out of range in CSV row {idx}: {field} must be between {low} and {high}. / "
                           f"قيمة خارج النطاق في صف CSV رقم {idx}: العمود {field} لازم يكون بين {low} و {high}.")
        out.append(value)
    return out[0], out[1]


def _known_medicines(db: Session, rows: list[dict]) -> dict[str, Medicine]:
    """Every medicine the file mentions, keyed by each GTIN form it is stored under."""
    # Normalize digits up front so a CSV typed on an Arabic keyboard matches stored ASCII barcodes.
    wanted = {normalize_digits(r.get("barcode") or "").strip() for r in rows} - {""}
    known: dict[str, Medicine] = {}
    # A GTIN in another padded form (carton GTIN-14 vs the stored EAN-13) is the same medicine, as in the create guard.
    wanted_list = sorted({f for w in wanted for f in _barcode_forms(w)})
    for start in range(0, len(wanted_list), 500):
        for med in db.query(Medicine).filter(Medicine.barcode.in_(wanted_list[start:start + 500])).order_by(Medicine.id.desc()).all():
            for f in _barcode_forms(med.barcode):
                known[f] = med

    return known


def _csv_number(row: dict, idx: int, column: str):
    """One numeric cell of a medicine row, read by the same rule as the catalogue import.

    Arabic-Indic and Persian digits, the Arabic decimal separator, the thousands mark, spaces and a currency mark all
    name the same value, so a file typed on an Arabic keyboard imports. A refusal names the column and the row: the
    old message said only "row 2", which left the pharmacist guessing which of five numbers was wrong.
    """
    raw = (row.get(column) or "").strip()
    if not raw:
        return None
    try:
        return parse_decimal(raw)
    except (ValueError, InvalidOperation):
        raise ApiError(400, "csv_numeric_invalid",
                       f"Invalid numeric value in CSV row {idx}: {column} '{raw}' is not a number. / "
                       f"قيمة رقمية غير صالحة في صف CSV رقم {idx}: العمود {column} '{raw}' ليس رقمًا.")


def _row_values(row: dict, idx: int, barcode: str, name_en: str, existing):
    """One row's prices, minimum stock and opening-stock lot, checked the way the create form checks them."""
    # a price column that is missing or blank keeps the current price of an existing medicine
    p_dec = _csv_number(row, idx, "purchase_price")
    s_dec = _csv_number(row, idx, "selling_price")
    m_dec = _csv_number(row, idx, "min_stock")
    p_price = float(p_dec) if p_dec is not None else float(existing.purchase_price if existing else 0)
    s_price = float(s_dec) if s_dec is not None else float(existing.selling_price if existing else 0)
    if m_dec is None:
        m_stock = 15
    elif m_dec != m_dec.to_integral_value():
        raise ApiError(400, "csv_numeric_invalid",
                       f"Invalid numeric value in CSV row {idx}: min_stock '{row.get('min_stock')}' must be a whole "
                       f"number. / قيمة رقمية غير صالحة في صف CSV رقم {idx}: العمود min_stock لازم يكون رقم صحيح.")
    else:
        m_stock = int(m_dec)
    if not (math.isfinite(p_price) and math.isfinite(s_price)):
        raise ApiError(400, "csv_numeric_invalid",
                       f"Invalid numeric value in CSV row {idx}: a price is not a finite number. / "
                       f"قيمة رقمية غير صالحة في صف CSV رقم {idx}: السعر غير صالح.")
    if not re.fullmatch(r"[\x21-\x7e]+", barcode):
        # same rule as the create/update schema: a scanner types visible ASCII only
        raise ApiError(400, "csv_numeric_invalid", f"Barcode in CSV row {idx} has spaces or non-ASCII characters.")
    if m_stock > MAX_UNITS or len(barcode) > 80 or len(name_en) > 160:
        raise ApiError(400, "csv_numeric_invalid", f"Value out of range in CSV row {idx} (stock above {MAX_UNITS}, barcode over 80 or name over 160 characters).")
    if p_price < 0 or s_price < 0 or m_stock < 0:
        raise ApiError(400, "csv_negative_values", f"Negative price or stock not allowed in CSV row {idx}.")
    if p_price > MAX_MONEY or s_price > MAX_MONEY:
        raise ApiError(400, "csv_price_too_large", f"Price is too large in CSV row {idx}.")
    p_price = money_float(D(p_price))  # piasters only, like every other price write
    s_price = money_float(D(s_price))
    lot = _csv_stock_lot(row, idx)

    return p_price, s_price, m_stock, lot


def _new_medicine(row: dict, barcode: str, name_en: str, purchase_price: float, selling_price: float, min_stock: int,
                  strips_per_box: int = 1, tablets_per_strip: int = 1) -> Medicine:
    """A medicine from one file row, with the same defaults the create form uses."""
    return Medicine(
        barcode=barcode,
        name_en=name_en,
        name_ar=strip_invisible(_unsanitize_csv_cell((row.get("name_ar") or name_en).strip())),
        brand_name=strip_invisible((row.get("brand_name") or "").strip()),
        active_ingredient=(row.get("active_ingredient") or "").strip(),
        category=(row.get("category") or "General").strip(),
        manufacturer=(row.get("manufacturer") or "").strip(),
        dosage_form=(row.get("dosage_form") or "Tablet").strip(),
        strength=(row.get("strength") or "").strip(),
        package_size=(row.get("package_size") or "").strip(),
        purchase_price=purchase_price,
        selling_price=selling_price,
        min_stock=min_stock,
        strips_per_box=strips_per_box,
        tablets_per_strip=tablets_per_strip,
        requires_prescription=str(row.get("requires_prescription", "")).lower() in ("true", "1", "yes"),
        storage_requirements=(row.get("storage_requirements") or "Room temp (<25°C)").strip(),
    )


def _write_opening_stock(db: Session, lots: list, current_user: User) -> int:
    """Add the file's opening stock as batches and stock movements, and answer how many units went in."""
    if not lots:
        return 0
    stock_units = 0
    if lots:
        db.flush()  # the new medicines get their ids
        branch_id = current_user.branch_id or (db.query(Branch.id).order_by(Branch.id).scalar() or 1)
        for n, (med, qty, expiry, batch_no, _idx) in enumerate(lots, start=1):
            number = batch_no  # always the printed lot: _csv_stock_lot refuses a row without one (#1462)
            batch = (db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id,
                                                    MedicineBatch.batch_number == number, MedicineBatch.expiry_date == expiry,
                                                    MedicineBatch.status == "active").first())
            # one door for stock with no document behind it: the owner's limit, the movement and the review line
            # live in increase_stock, not in this loop (#2298)
            stock_increase.increase_stock(
                db, user=current_user, medicine=med, branch_id=branch_id, quantity=qty, source="csv_import",
                batch=batch, batch_number=number, expiry_date=expiry, reference_type="CSV_STOCK",
                reason="Opening stock from CSV import",
            )
            stock_units += qty
        log_audit(db, "OPENING_STOCK_IMPORTED", "medicine", details=f"CSV import: {stock_units} units in {len(lots)} batches.",
                  user=current_user, severity="warning")
    return stock_units


def _import_medicines_csv_locked(db: Session, current_user: User, data: bytes, add_stock_to_existing: bool = False) -> dict:
    rows, provided, ignored_headers = _read_import_csv(data)
    known = _known_medicines(db, rows)
    # a file with no strip columns imports medicines that can only be sold by the box: the answer says so instead of
    # returning a silent 200 that leaves the pharmacist with a dead strip field and no explanation
    pack_warnings: list[dict] = []
    if not set(_PACK_FIELDS) & set(provided):
        pack_warnings.append({
            "code": "strips_columns_missing",
            "message": "The file has no strips_per_box / tablets_per_strip column, so every medicine imported from it "
                       "can be sold by the box only. Add both columns and import again to sell by strip or tablet. / "
                       "الملف مافيهوش عمود strips_per_box أو tablets_per_strip، فكل دواء مستورد منه هيتاع بالعلبة بس. "
                       "ضيف العمودين واستورد تاني لو عايز تبيع بالشريط أو القرص.",
        })
    seen_rows: dict[str, int] = {}
    created = 0
    updated = 0
    reactivated = 0
    lots: list = []          # (medicine, quantity, expiry, batch_number): written after the medicines have ids
    stock_skipped = 0
    for idx, row in enumerate(rows, start=2):
        barcode = normalize_digits(row.get("barcode") or "").strip()
        name_en = (row.get("name_en") or "").strip()
        if not barcode or not name_en:
            continue
        gtin_key = _barcode_forms(barcode)[0]  # the same GTIN in any padded form shares one key
        if gtin_key in seen_rows:
            raise ApiError(
                400, "csv_duplicate_barcode",
                f"Duplicate barcode {barcode} in CSV rows {seen_rows[gtin_key]} and {idx}.",
            )
        seen_rows[gtin_key] = idx
        name_en = _unsanitize_csv_cell(name_en)
        existing = known.get(barcode)
        p_price, s_price, m_stock, lot = _row_values(row, idx, barcode, name_en, existing)
        strips, tablets = _pack_values(row, idx, existing)

        if existing:
            existing.name_en = name_en
            existing.name_ar = strip_invisible(_unsanitize_csv_cell((row.get("name_ar") or existing.name_ar).strip()))
            existing.active_ingredient = _unsanitize_csv_cell((row.get("active_ingredient") or existing.active_ingredient).strip())
            changes = [
                f"{field}: {getattr(existing, field)} -> {new}"
                for field, new in (("purchase_price", p_price), ("selling_price", s_price))
                if D(getattr(existing, field)) != D(new)
            ]
            if changes:
                log_audit(db, "MEDICINE_PRICE_CHANGED", "medicine", str(existing.id),
                          f"{existing.name_en} (CSV import): " + "; ".join(changes), user=current_user, severity="warning")
            existing.purchase_price = p_price
            # This path had no limit and wrote no price-history row at all: measured, a file moving 100.00 to 320.00
            # left `medicine_price_history` empty and only an audit string behind (#1969 follow-up).
            # A price file uploaded by the owner is its own approval: they chose the prices and can see them. A pharmacist
            # uploading the same jump is refused (403) and the whole file fails - a silently skipped row in a
            # money path is worse than a failed import, because the screen looks like it worked.
            old_selling = D(existing.selling_price or 0)
            price_change_guard.apply(db, existing, D(s_price), approved=has_role(current_user, "admin"),
                                     source="csv_import", user=current_user)
            # The official price is the public ceiling, and this import is the only route that brings it in (#2349).
            # It goes through plan_price_change so both importers obey one rule: a shelf price that followed the
            # ceiling follows it, one above the ceiling is capped, and one below it is the pharmacy's own discount and
            # is left alone.
            official = _csv_number(row, idx, "official_price")
            file_named_a_shelf_price = bool((row.get("selling_price") or "").strip())
            if official is not None:
                change = plan_price_change(
                    None if existing.official_price is None else D(existing.official_price),
                    old_selling, official)
                if change.official_changed:
                    db.add(MedicinePriceHistory(
                        medicine_id=existing.id, field="official_price",
                        old_value=None if change.old_official is None else money_float(change.old_official),
                        new_value=money_float(change.new_official),
                        rule=change.selling_rule if change.old_official is None else "file",
                        effective_date=clock.today(), user_id=current_user.id))
                    existing.official_price = money_float(change.new_official)
                existing.official_price_updated_at = clock.now()
                if file_named_a_shelf_price:
                    # The ceiling is a ceiling: a shelf price the file names above it comes down to it, and the answer
                    # says so rather than capping in silence. A price below it is the pharmacy's discount and is left
                    # alone. Same rule and same wording as the catalogue import's selling_above_official warning.
                    if D(s_price) > change.new_official:
                        price_change_guard.apply(db, existing, change.new_official,
                                                 approved=has_role(current_user, "admin"),
                                                 source="csv_import", user=current_user, rule="capped")
                        pack_warnings.append({
                            "code": "selling_above_official",
                            "row": idx,
                            "message": f"Row {idx}: the file's selling price {s_price} is above the official price "
                                       f"{change.new_official}, so it was capped to it. / السطر {idx}: سعر البيع في "
                                       f"الملف {s_price} فوق السعر الرسمي {change.new_official}، فاتقصّ للسعر الرسمي.",
                        })
                elif change.selling_changed:
                    # the file named no shelf price, so the shelf follows the ceiling the same way the catalogue import
                    # makes it follow
                    price_change_guard.apply(db, existing, change.new_selling, approved=has_role(current_user, "admin"),
                                             source="csv_import", user=current_user, rule=change.selling_rule)
            if (existing.strips_per_box, existing.tablets_per_strip) != (strips, tablets):
                if _pack_locked_by_stock(db, existing.id):
                    # the same rule the edit form applies (#1477): changing the pack under stock re-counts the shelf
                    # in the new pack while the ledger keeps the old one, and the difference reads as shrinkage
                    pack_warnings.append({
                        "code": "pack_kept_with_stock",
                        "row": idx,
                        "message": f"Row {idx}: {existing.name_en} still holds stock, so its pack was left as it is. "
                                   f"Clear the stock first, then set the pack. / السطر {idx}: {existing.name_en} لسه "
                                   f"فيه رصيد، فمقاس العلبة اتساب زي ما هو. صرّف الرصيد الأول وبعدين غيّر المقاس.",
                    })
                else:
                    existing.strips_per_box, existing.tablets_per_strip = strips, tablets
            if not existing.is_active:
                existing.is_active = True  # a row in the import file means the medicine is sold again
                reactivated += 1
            updated += 1
            if lot and add_stock_to_existing:
                from app.modules.inventory.recall_service import is_recalled
                if lot[2] and is_recalled(db, existing.id, lot[2]):  # same rule as receiving a purchase
                    raise ApiError(400, "batch_recalled", f"Row {idx}: lot {lot[2]} is under an open recall and cannot be added. Nothing was imported.")
                lots.append((existing, *lot, idx))
            elif lot:
                stock_skipped += 1
        else:
            new_med = _new_medicine(row, barcode, name_en, p_price, s_price, m_stock, strips, tablets)
            official = _csv_number(row, idx, "official_price")
            if official is not None:  # a new medicine has no old price to compare, so the file's ceiling is the one
                new_med.official_price = money_float(official)
                new_med.official_price_updated_at = clock.now()
            db.add(new_med)
            if lot:
                lots.append((new_med, *lot, idx))
            created += 1
    stock_units = _write_opening_stock(db, lots, current_user)
    log_audit(db, "MEDICINES_IMPORTED", "medicine", details=f"CSV import: {created} created, {updated} updated, {reactivated} reactivated.", user=current_user)
    db.commit()
    result = {"created": created, "updated": updated, "reactivated": reactivated,
              "columns_ignored": ignored_headers}
    if pack_warnings:
        result["warnings"] = pack_warnings
    if lots or stock_skipped:  # the answer keeps its old shape unless the file had opening-stock columns with quantities
        result.update({"stock_batches": len(lots), "stock_units": stock_units, "stock_skipped_existing": stock_skipped})
    return result


GTIN_LENGTHS = (8, 12, 13, 14)


def _barcode_forms(barcode: str) -> list:
    """The barcode plus, for a numeric 8/12/13/14-digit GTIN, its zero-padded and unpadded forms."""
    forms = {barcode}
    if barcode.isascii() and barcode.isdigit() and len(barcode) in GTIN_LENGTHS:
        core = barcode.lstrip("0")
        forms |= {core.zfill(n) for n in GTIN_LENGTHS if len(core) <= n}
    return sorted(forms)


def _barcode_taken(db: Session, barcode: str, exclude_id: Optional[int] = None) -> bool:
    """True when another medicine already answers to this barcode. A numeric 8/12/13/14-digit code is the same
    GTIN as its zero-padded or unpadded forms (EAN-13 6221001999008 is GTIN-14 06221001999008), so those count
    as one barcode: otherwise a GS1 scan and a plain scan can bill different products. Other barcodes compare
    as exact strings."""
    q = db.query(Medicine.id).filter(Medicine.barcode.in_(_barcode_forms(barcode)))
    if exclude_id is not None:
        q = q.filter(Medicine.id != exclude_id)
    return q.first() is not None


MEDICINES_WRITE_LOCK_KEY = 0x4D454449  # "MEDI": serializes medicine and batch creation across workers


def _with_price_warning(med: Medicine, out: dict) -> dict:
    """A selling price below the purchase cost is legal (clearance) but almost always a typo:
    tell the caller with a machine-readable warning key; nothing is refused."""
    if D(med.purchase_price) > 0 and D(med.selling_price) < D(med.purchase_price):
        out["warning"] = "selling_below_cost"
    return out


def create_medicine(db: Session, current_user: User, payload: MedicineCreate) -> dict:
    with advisory_write_lock(db, MEDICINES_WRITE_LOCK_KEY):
        return _create_medicine_locked(db, current_user, payload)


def _create_medicine_locked(db: Session, current_user: User, payload: MedicineCreate) -> dict:
    # Store barcodes as ASCII digits: scanners send ASCII, so an Arabic-Indic barcode would never scan.
    barcode = normalize_digits(payload.barcode).strip()
    if payload.barcode_kind == "in_store":
        # A pack with no printed barcode: the server generates one from the importer's own EAN-13 prefix-2 generator,
        # never a random number shaped like a manufacturer's GTIN (#1737).
        barcode = _in_store_barcode(db, payload, barcode)
    elif not barcode:
        raise ApiError(400, "medicine_barcode_required",
                       "A printed barcode is required. Choose 'no barcode on the pack' to have one generated.")
    _check_create_payload(db, payload, barcode)
    med = _medicine_from_payload(payload, barcode)
    db.add(med)
    db.flush()
    if payload.initial_quantity > 0:
        _add_initial_batch(db, med, payload, current_user)
    log_audit(db, "MEDICINE_CREATED", "medicine", str(med.id), f"Added {med.name_en} ({med.barcode})", user=current_user)
    _commit_new_medicine(db)
    db.refresh(med)
    return _with_price_warning(med, serialize_medicine(med))


def _in_store_barcode(db: Session, payload: MedicineCreate, typed: str) -> str:
    """The in-store code for a pack that carries none: deterministic from the product, unique in the catalogue.

    A typed code wins: the pharmacist may have scanned the pack's own in-store sticker. Otherwise the seed is the same
    product key the importer uses, so re-adding the same product gives the same code."""
    if typed:
        return typed
    seed = product_key(payload.name_en, payload.name_ar, payload.strength, payload.dosage_form,
                       payload.package_size, payload.manufacturer) or payload.name_en
    attempt = 0
    code = internal_barcode(seed, attempt)
    while _barcode_taken(db, code):
        attempt += 1
        code = internal_barcode(seed, attempt)
    return code


def barcodes_failing_check_digit(db: Session) -> dict:
    """Medicines whose barcode claims to be a GTIN but fails the GS1 check digit - a review, never a rewrite (#1737).

    The old add-medicine form invented a barcode shaped like an Egyptian GTIN (622 prefix) without computing the check
    digit, so these codes are almost certainly not on any pack. They are listed for the owner to resolve because a
    wrong barcode may already be printed on a shelf label: rewriting it here would break the label and the recall trail.
    A real printed GTIN always passes, so a code that fails is either mistyped or generated.
    """
    from app.modules.catalog.importing.normalize import gs1_check_digit

    suspects = []
    query = db.query(Medicine).filter(Medicine.barcode.isnot(None), Medicine.barcode_reviewed_at.is_(None))
    for med in query.all():
        code = (med.barcode or "").strip()
        if not code.isdigit() or len(code) not in (8, 12, 13, 14):
            continue  # not a GTIN shape: a supplier's own code, nothing to check
        if gs1_check_digit(code[:-1]) == int(code[-1]):
            continue
        suspects.append({"id": med.id, "name_en": med.name_en, "name_ar": med.name_ar,
                         "barcode": code, "barcode_kind": getattr(med, "barcode_kind", "printed"),
                         "starts_with_egypt_prefix": code.startswith("622")})
    return {"count": len(suspects), "medicines": suspects}


def resolve_barcode_review(db: Session, current_user: User, medicine_id: int, action: str) -> dict:
    """The owner's answer on one flagged barcode: keep the number, or replace it with a generated in-store one (#1737).

    Neither path rewrites silently: "kept" records the decision and leaves the code exactly as it is (it may already be
    on a shelf label), and "replaced" goes through the same in_store generation as the add form. Both are audited with
    who and when, and the medicine drops out of the review list either way.
    """
    if action not in ("kept", "replaced"):
        raise ApiError(400, "barcode_review_action_invalid", "Action must be 'kept' or 'replaced'.")
    with WRITE_LOCK:
        med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
        if not med:
            raise ApiError(404, "medicine_not_found", "Medicine not found.")
        before = med.barcode
        if action == "replaced":
            if getattr(med, "barcode_kind", "printed") == "in_store":
                pass  # already an in-store code: nothing to regenerate, the decision is what is recorded
            else:
                payload = MedicineCreate(name_en=med.name_en, name_ar=med.name_ar, barcode="", barcode_kind="in_store",
                                         purchase_price=med.purchase_price, selling_price=med.selling_price)
                med.barcode = _in_store_barcode(db, payload, "")
                med.barcode_kind = "in_store"
        med.barcode_reviewed_at = clock.now()
        med.barcode_review_action = action
        log_audit(db, "MEDICINE_BARCODE_REVIEWED", "medicine", str(med.id),
                  f"{action} {before}" + (f" -> {med.barcode}" if action == "replaced" else ""), user=current_user)
        db.commit()
        db.refresh(med)
        return {"id": med.id, "barcode": med.barcode, "barcode_kind": getattr(med, "barcode_kind", "printed"),
                "barcode_reviewed_at": med.barcode_reviewed_at.isoformat() if med.barcode_reviewed_at else None,
                "barcode_review_action": med.barcode_review_action}


def _check_create_payload(db: Session, payload: MedicineCreate, barcode: str) -> None:
    """Everything that can refuse the create before a row is written."""
    if _barcode_taken(db, barcode):
        raise ApiError(400, "medicine_barcode_taken", "A medicine with this barcode already exists.")
    if payload.manufacture_date and payload.expiry_date and payload.expiry_date <= payload.manufacture_date:
        raise ApiError(400, "batch_dates_invalid", "Expiry date must be after manufacture date.")
    if payload.initial_quantity > 0 and payload.branch_id and not db.query(Branch.id).filter(Branch.id == payload.branch_id).first():
        raise ApiError(404, "branch_not_found", "Branch not found.")
    # Opening stock sits under a lot, and a lot number is the one printed on the pack. It is never
    # generated here: a made-up number is not the lot a recall looks up (#1462).
    if payload.initial_quantity > 0 and not (payload.batch_number or "").strip():
        raise ApiError(400, "batch_number_required", "Batch number cannot be empty.")


def _medicine_from_payload(payload: MedicineCreate, barcode: str) -> Medicine:
    """The medicine row this payload describes, before it is added to the session."""
    return Medicine(
        name_en=payload.name_en.strip(),
        name_ar=strip_invisible(payload.name_ar).strip(),
        brand_name=strip_invisible(payload.brand_name).strip(),
        active_ingredient=payload.active_ingredient.strip(),
        barcode=barcode,
        barcode_kind=payload.barcode_kind,
        category=payload.category.strip(),
        manufacturer=payload.manufacturer.strip(),
        dosage_form=payload.dosage_form.strip(),
        strength=payload.strength.strip(),
        package_size=payload.package_size.strip(),
        purchase_price=money_for_column(Medicine.purchase_price, D(payload.purchase_price)),
        selling_price=money_for_column(Medicine.selling_price, D(payload.selling_price)),
        min_stock=payload.min_stock,
        storage_requirements=payload.storage_requirements.strip(),
        image_url=payload.image_url.strip(),
        requires_prescription=payload.requires_prescription,
        controlled_class=payload.controlled_class,
        strips_per_box=payload.strips_per_box,
        tablets_per_strip=payload.tablets_per_strip,
    )


def _add_initial_batch(db: Session, med: Medicine, payload: MedicineCreate, current_user: User) -> None:
    """The opening batch and its ledger movement, when the create comes with stock."""
    branch_id = payload.branch_id or current_user.branch_id
    if not branch_id:
        main_branch = db.query(Branch).first()
        branch_id = main_branch.id if main_branch else 1
    expiry = payload.expiry_date or (clock.today() + timedelta(days=365))
    batch_status = "expired" if expiry <= clock.today() else "active"
    batch = MedicineBatch(
        medicine_id=med.id,
        branch_id=branch_id,
        batch_number=payload.batch_number.strip(),
        manufacture_date=payload.manufacture_date or clock.today(),
        expiry_date=expiry,
        quantity=payload.initial_quantity,
        initial_quantity=payload.initial_quantity,
        purchase_price=med.purchase_price,
        selling_price=med.selling_price,
        status=batch_status,
    )
    db.add(batch)
    db.flush()
    db.add(
        StockMovement(
            medicine_id=med.id,
            batch_id=batch.id,
            branch_id=branch_id,
            movement_type="adjustment_in",
            **ledger_row(med, payload.initial_quantity),
            **movement_cost(med.purchase_price, med),
            reason="Initial stock on medicine creation",
            user_id=current_user.id,
        )
    )


def _commit_new_medicine(db: Session) -> None:
    """Commit, and turn the barcode index's own refusal into the same error the check above raises."""
    try:
        db.commit()
    except IntegrityError as exc:  # the barcode index is the real guard: two terminals, one winner
        db.rollback()
        raise ApiError(400, "medicine_barcode_taken", "A medicine with this barcode already exists.") from exc


def update_medicine(db: Session, current_user: User, medicine_id: int, payload: MedicineUpdate, if_match: Optional[str]) -> dict:
    with WRITE_LOCK:
        med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
        if not med:
            raise ApiError(404, "medicine_not_found", "Medicine not found.")
        if not if_match_ok(if_match, medicine_etag(med)):
            raise ApiError(412, "medicine_changed_elsewhere", PRECONDITION_DETAIL)

        update_data = payload.model_dump(exclude_unset=True)
        # The approval switch is part of the request, not a column: it never reaches the row.
        approved_price_move = bool(update_data.pop("allow_large_price_change", False))
        if approved_price_move and not has_role(current_user, "admin"):
            # A switch any caller can flip is not an approval: past the limit, the owner is the one who says yes.
            raise ApiError(403, "price_change_needs_owner",
                           "Only the owner can approve a selling-price change past the limit.",
                           detail_ar="تعديل سعر البيع فوق الحد المسموح محتاج موافقة صاحب الصيدلية، مش من الكاشير.")
        if "barcode" in update_data:
            update_data["barcode"] = normalize_digits(update_data["barcode"]).strip()
            if _barcode_taken(db, update_data["barcode"], exclude_id=medicine_id):
                raise ApiError(400, "medicine_barcode_taken", "Another medicine already uses this barcode.")
        for key in ("name_ar", "brand_name"):
            if isinstance(update_data.get(key), str):
                update_data[key] = strip_invisible(update_data[key]).strip()
        # One limit on a selling-price move, the same number the catalogue import reads (#1969, #1973): past it the
        # edit is refused unless the request carries the explicit approval, and the percentage it moved is written
        # into the review line below either way.
        price_limit = price_change_guard.limit_pct(get_settings_dict(db))
        price_move_pct = None
        # apply moves the price, so the review line below reads the old one from here rather than from the row it has
        # already changed - otherwise the line would say the price never moved and the audit would stay silent.
        old_selling_snapshot = D(med.selling_price)
        if "selling_price" in update_data:
            # The form is one writer among several: it moves the price through the one entry point, which measures the
            # move, raises the refusal and records the history row itself (#1969 follow-up).
            price_row = price_change_guard.apply(
                db, med, money_round(D(update_data["selling_price"])), approved=approved_price_move,
                source="form", user=current_user, effective_date=clock.today(), rule="manual")
            # apply hands back the history row it wrote, so the review line measures the move it recorded
            price_move_pct = (price_change_guard.change_pct(price_row.old_value, price_row.new_value)
                              if price_row is not None else None)
        price_changes = []
        for field in ("selling_price", "purchase_price"):
            if field not in update_data:
                continue
            old_value = old_selling_snapshot if field == "selling_price" else D(getattr(med, field, None))
            new_value = money_round(D(update_data[field]))
            if old_value == new_value:
                continue
            # both sides at the price columns' own four decimals: a price that arrives as a JSON number 75.0 must
            # read 75.0000 beside the 68.0000 the row already holds, or the review line hides the move it records
            line = (f"{field}: {D(old_value).quantize(PRICE_PLACES, ROUND_HALF_UP)}"
                    f" -> {D(new_value).quantize(PRICE_PLACES, ROUND_HALF_UP)}")
            if field == "selling_price":
                if price_move_pct is None:
                    line += " (no old price to measure a change from)"
                else:
                    line += f" ({price_move_pct:+.1f}%)"
                if approved_price_move and (price_move_pct is None or abs(price_move_pct) > price_limit):
                    line += f" [approved above the {price_limit.normalize():f}% limit]"
            price_changes.append(line)
        class_change = None
        class_before = (med.controlled_class or "").strip()
        if "controlled_class" in update_data and class_before != (update_data["controlled_class"] or "").strip():
            class_change = f"{med.controlled_class or 'none'} -> {update_data['controlled_class'] or 'none'}"
        for key, value in update_data.items():
            if key == "selling_price":
                continue  # apply already moved it, and recorded the move
            setattr(med, key, money_float(D(value)) if key in ("purchase_price", "selling_price") else value)
        if price_changes:
            log_audit(
                db, "MEDICINE_PRICE_CHANGED", "medicine", str(med.id),
                f"{med.name_en}: " + "; ".join(price_changes), user=current_user, severity="warning",
            )
        if class_change:
            # un-flagging a medicine drops it from the controlled register, so the change is a warning in the audit log
            log_audit(db, "CONTROLLED_CLASS_CHANGED", "medicine", str(med.id), f"{med.name_en}: {class_change}", user=current_user, severity="warning")
            # the register starts when the medicine became controlled: its earlier sales were ordinary sales, not
            # dispensing, and must not appear there as "missing prescription". Un-flagging clears the mark, so
            # flagging it again later starts a fresh window instead of reaching back over the gap.
            if not (med.controlled_class or "").strip():
                med.controlled_since = None
            elif not class_before:
                med.controlled_since = local_now()
        log_audit(db, "MEDICINE_UPDATED", "medicine", str(med.id), f"Updated fields: {', '.join(update_data.keys())}", user=current_user)
        db.commit()
        db.refresh(med)
    return _with_price_warning(med, serialize_medicine(med))


def deactivate_medicine(db: Session, current_user: User, medicine_id: int, if_match: Optional[str]) -> dict:
    with WRITE_LOCK:
        med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
        if not med:
            raise ApiError(404, "medicine_not_found", "Medicine not found.")
        if not if_match_ok(if_match, medicine_etag(med)):
            raise ApiError(412, "medicine_changed_elsewhere", PRECONDITION_DETAIL)
        med.is_active = False
        log_audit(db, "MEDICINE_DEACTIVATED", "medicine", str(med.id), f"Deactivated {med.name_en}", user=current_user)
        db.commit()
    return {"status": "deactivated", "id": medicine_id}


def add_medicine_batch(db: Session, current_user: User, payload: BatchCreate) -> dict:
    # Two terminals adding the same batch at once both passed the duplicate check and the stock was counted twice.
    # The lock serializes the check-then-insert; the partial unique index on active batches is the backstop.
    with advisory_write_lock(db, MEDICINES_WRITE_LOCK_KEY):
        return _add_medicine_batch_locked(db, current_user, payload)


def correct_batch_expiry(db: Session, current_user: User, batch_id: int, payload: BatchExpiryCorrect) -> dict:
    """Fix a batch's expiry date - and its selling price, through the price guard.

    A batch price is what the till charges under `pricing_policy=batch_price`, so it is a selling price like the
    medicine's default one. It used to be accepted by this endpoint and silently dropped (#2385).

    A wrong expiry is the one field that decides whether stock may be sold, and until now it was permanent: the
    batch could not be edited at all, so a typo meant either selling expired stock or writing off good stock. The
    correction may move the date either way - a box found on the shelf that is already expired is the discovery,
    not the error - and it is audited as a warning with both dates, because it changes what the shop may sell.
    """
    with advisory_write_lock(db, MEDICINES_WRITE_LOCK_KEY):
        return _correct_batch_expiry_locked(db, current_user, batch_id, payload)


def _lot_date_taken(batch_number: str, expiry, *, adding: bool = False) -> str:
    """The refusal when two rows of one lot would carry the same expiry date (#1906).

    The sentence this replaces - "Batch 'X' already exists for this medicine at this branch" - was true of the row
    the user was editing, named neither field in conflict, and told them nothing to do. It also made the correction
    path circular: it used to advise adding the lot again with the corrected date, and this same sentence refused
    that add. Both refusals now name the date that is taken and the way out.
    """
    day = expiry.strftime("%d/%m/%Y")
    if adding:
        return (f"Batch '{batch_number}' with expiry {day} already exists for this medicine at this branch. "
                f"Add the stock to that batch, or use the expiry date printed on the box.")
    return (f"Lot '{batch_number}' already has a batch in this branch expiring on {day}. "
            f"Choose a different expiry date for this batch, or correct that one instead.")


def _refuse_taken_lot_date(db: Session, batch: MedicineBatch, expiry) -> None:
    """Refuse a correction onto a date another active row of the same lot already carries, naming the date.

    The partial unique index is the authority; this reads the row it would collide with so the refusal can say
    which date is taken instead of "the batch exists" to a user who is editing that batch.
    """
    clash = db.query(MedicineBatch).filter(
        MedicineBatch.id != batch.id,
        MedicineBatch.medicine_id == batch.medicine_id,
        MedicineBatch.branch_id == batch.branch_id,
        func.lower(MedicineBatch.batch_number) == batch.batch_number.lower(),
        MedicineBatch.expiry_date == expiry,
        MedicineBatch.status == "active",
    ).first()
    if clash:
        raise ApiError(400, "batch_duplicate", _lot_date_taken(clash.batch_number, expiry))


def _correct_batch_expiry_locked(db: Session, current_user: User, batch_id: int, payload: BatchExpiryCorrect) -> dict:
    batch = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first()
    if not batch:
        raise ApiError(404, "batch_not_found", "Batch not found.")
    if batch.status in ("disposed", "returned", "recalled"):
        # the stock is off the shelf or quarantined: its dates are history, and a later sale cannot read them
        raise ApiError(400, "batch_not_editable", "This batch is disposed, returned or under recall; its expiry cannot be changed.")
    # A wrong expiry on the shelf is a safety problem, not a bookkeeping one: it can make an expired box look
    # sellable, and it hides a good box from the FEFO order. The correction is therefore allowed even when units
    # have left the lot - the alternative the refusal used to name (write the lot off and re-add it) threw the
    # remaining good stock away as an expense and erased the profit on what had already been sold (#1790). What
    # still refuses is a date another row of the same lot already carries, which the index enforces below.
    manufacture = payload.manufacture_date if payload.manufacture_date is not None else batch.manufacture_date
    if manufacture and payload.expiry_date <= manufacture:
        raise ApiError(400, "batch_dates_invalid", "Expiry date must be after manufacture date.")
    previous = batch.expiry_date
    changed = previous != payload.expiry_date or (payload.manufacture_date is not None and payload.manufacture_date != batch.manufacture_date)
    price_row = None
    if payload.selling_price is not None:
        # measured from the lot's own price: this is a move on a price that already exists, not a new lot entering
        price_row = price_change_guard.apply_to_batch(
            db, batch, money_round(D(payload.selling_price)), approved=payload.approve_price_change,
            source="batch", user=current_user, effective_date=clock.today(), rule="manual")
        if price_row is not None:
            log_audit(
                db, "BATCH_PRICE_CORRECTED", "batch", str(batch.id),
                f"Batch {batch.batch_number}: selling price {price_row.old_value} -> {price_row.new_value}",
                user=current_user, severity="warning",
            )
    if changed:
        number = batch.batch_number
        _refuse_taken_lot_date(db, batch, payload.expiry_date)
        batch.expiry_date = payload.expiry_date
        if payload.manufacture_date is not None:
            batch.manufacture_date = payload.manufacture_date
        today = clock.today()
        if batch.status == "active" and batch.expiry_date <= today:
            batch.status = "expired"
        elif batch.status == "expired" and batch.expiry_date > today:
            batch.status = "active"
        log_audit(
            db, "BATCH_EXPIRY_CORRECTED", "batch", str(batch.id),
            f"Batch {batch.batch_number}: expiry {previous} -> {batch.expiry_date}",
            user=current_user, severity="warning",
        )
    if changed or price_row is not None:
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            # the check above normally names the row this collides with; this is the race losing its backstop, and
            # the date to report is the one the user asked for either way
            raise ApiError(400, "batch_duplicate", _lot_date_taken(batch.batch_number, payload.expiry_date))
        db.refresh(batch)
    return {
        "id": batch.id,
        "medicine_id": batch.medicine_id,
        "branch_id": batch.branch_id,
        "batch_number": batch.batch_number,
        "manufacture_date": batch.manufacture_date.isoformat() if batch.manufacture_date else None,
        "expiry_date": batch.expiry_date.isoformat(),
        "previous_expiry_date": previous.isoformat(),
        "status": batch.status,
        "changed": changed,
        # the price moved even when the expiry did not: a caller that sent both gets both answers
        "price_changed": price_row is not None,
        "selling_price": None if batch.selling_price is None else float(batch.selling_price),
    }


def _add_medicine_batch_locked(db: Session, current_user: User, payload: BatchCreate) -> dict:
    med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
    if not med:
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    if not med.is_active:
        raise ApiError(400, "medicine_inactive", "This medicine is inactive. Reactivate it before adding a batch.")
    if payload.manufacture_date and payload.expiry_date <= payload.manufacture_date:
        raise ApiError(400, "batch_dates_invalid", "Expiry date must be after manufacture date.")
    # The purchase path already refuses expired stock (batch_expired), and a batch added here is day-to-day stock
    # entry, not a migration: accepting it would put unsellable boxes on the shelf with a 200 and no warning. The
    # catalogue import keeps its own rule (past expiry stored as expired, with a warning) because that path moves an
    # existing shop in, and the correction route below is how a wrong date gets fixed afterwards.
    if payload.expiry_date <= clock.today():
        raise ApiError(400, "batch_expired", "Cannot add an already-expired medicine batch.")
    if not db.query(Branch.id).filter(Branch.id == payload.branch_id).first():
        raise ApiError(404, "branch_not_found", "Branch not found.")
    if payload.supplier_id is not None and not db.query(Supplier.id).filter(Supplier.id == payload.supplier_id).first():
        raise ApiError(404, "supplier_not_found", "Supplier not found.")
    from app.modules.inventory.recall_service import is_recalled
    if is_recalled(db, payload.medicine_id, payload.batch_number):  # same rule as receiving a purchase
        raise ApiError(400, "batch_recalled", f"Lot {payload.batch_number} is under an open recall and cannot be added.")
    # the same conditions as uq_batch_active_number: the number AND the expiry. A corrected expiry for the same
    # printed number is a different lot row on purpose (that is how a supplier's corrected date is taken in), so the
    # guard must not refuse what the index allows (#1790).
    if db.query(MedicineBatch.id).filter(
        MedicineBatch.medicine_id == payload.medicine_id,
        MedicineBatch.branch_id == payload.branch_id,
        func.lower(MedicineBatch.batch_number) == payload.batch_number.lower(),  # 'zz1' is the lot 'ZZ1' (recalls match the same way)
        MedicineBatch.expiry_date == payload.expiry_date,
        MedicineBatch.status == "active",
    ).first():
        raise ApiError(400, "batch_duplicate", _lot_date_taken(payload.batch_number, payload.expiry_date, adding=True))

    # A new lot is stock appearing with no document behind it, exactly like the manual screen: it answers the same
    # owner limit, measured on the medicine's whole shelf, before anything is written (#2298).
    verdict = stock_increase.refuse_over_shelf(db, current_user, med, payload.branch_id, payload.quantity)

    batch = MedicineBatch(
        medicine_id=payload.medicine_id,
        branch_id=payload.branch_id,
        supplier_id=payload.supplier_id,
        batch_number=payload.batch_number,
        manufacture_date=payload.manufacture_date,
        expiry_date=payload.expiry_date,
        quantity=payload.quantity,
        initial_quantity=payload.quantity,
        purchase_price=money_for_column(MedicineBatch.purchase_price, D(payload.purchase_price)),
        # the lot enters at the medicine's price; a price in the payload moves it through the guard just below, so a
        # lot cannot arrive carrying a price the limit never saw (#2385)
        selling_price=med.selling_price,
        status="active",  # an expired batch cannot reach this line: refused above
    )
    db.add(batch)
    db.flush()
    stock_increase.review_line(db, current_user, batch, verdict, "batch_create")
    if payload.selling_price is not None:
        price_change_guard.apply_to_batch(
            db, batch, money_round(D(payload.selling_price)), approved=payload.approve_price_change,
            source="batch", user=current_user, reference=med.selling_price,
            effective_date=clock.today(), rule="manual")
    db.add(
        StockMovement(
            medicine_id=med.id,
            batch_id=batch.id,
            branch_id=payload.branch_id,
            movement_type="purchase",
            # a batch typed onto the shelf has no purchase order behind it: the reference says which path it came
            # from, and the ledger books it as a stock adjustment instead of waiting for a receipt that never comes
            reference_type="BATCH",
            **ledger_row(med, payload.quantity),
            **movement_cost(batch.purchase_price, med),
            reason=f"New batch {batch.batch_number} added",
            user_id=current_user.id,
        )
    )
    log_audit(db, "BATCH_ADDED", "batch", str(batch.id), f"Batch {batch.batch_number} (+{payload.quantity}) for {med.name_en}", user=current_user)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ApiError(400, "batch_duplicate", _lot_date_taken(payload.batch_number, payload.expiry_date, adding=True)) from exc
    return {"id": batch.id, "batch_number": batch.batch_number, "quantity": batch.quantity}


def _movement_per_tablet(mv) -> Optional[float]:
    """What one tablet of this movement cost: the stored tablet cost, or the box price over the row's own pack."""
    if mv.unit_cost_per_tablet is not None:
        return float(mv.unit_cost_per_tablet)
    if mv.unit_cost is not None and mv.units_per_box:
        return float(round(D(mv.unit_cost) / D(mv.units_per_box), 4))
    return None


def _movement_value(mv) -> Optional[float]:
    per_tablet = _movement_per_tablet(mv)
    return money_float(money_round(D(mv.quantity_change) * D(per_tablet))) if per_tablet is not None else None


def medicine_history(db: Session, current_user: User, medicine_id: int) -> list:
    if not db.query(Medicine.id).filter(Medicine.id == medicine_id).first():
        raise ApiError(404, "medicine_not_found", "Medicine not found.")
    movements = (
        db.query(StockMovement)
        .options(joinedload(StockMovement.branch), joinedload(StockMovement.user), joinedload(StockMovement.batch))
        .filter(StockMovement.medicine_id == medicine_id)
        .order_by(StockMovement.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": movement.id,
            "movement_type": movement.movement_type,
            "quantity_change": movement.quantity_change,  # tablets, the smallest sellable unit
            "unit": "tablet",
            "units_per_box": movement.units_per_box,
            **({"unit_cost": movement.unit_cost, "unit_cost_unit": movement.cost_basis or "unknown",
                "unit_cost_per_tablet": _movement_per_tablet(movement), "unit_cost_per_tablet_unit": "tablet",
                "value": _movement_value(movement)} if can_see_cost(current_user) else {}),
            "batch_number": movement.batch.batch_number if movement.batch else "",
            "branch_name_en": movement.branch.name_en if movement.branch else "",
            "branch_name_ar": movement.branch.name_ar if movement.branch else "",
            "reason": movement.reason,
            "user_name": movement.user.full_name_en if movement.user else "System",
            "created_at": movement.created_at.isoformat(),
        }
        for movement in movements
    ]
