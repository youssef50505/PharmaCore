"""Raw row -> CleanRow. Every problem is a Issue with a code, so the UI can translate it and tests can assert on it."""
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from app.modules.catalog.importing import normalize as N
from app.modules.catalog.importing.readers import RawRow
from app.modules.catalog.importing.schema import MAX_LENGTH, ImportOptions
from app.core import clock
from app.schemas.catalog_inventory import MAX_UNITS
from app.schemas.common import MAX_MONEY

_ARABIC_LETTERS = re.compile("[\u0621-\u064A]")
_LATIN_LETTERS = re.compile("[A-Za-z]")

# dosage form spellings -> the English names the rest of the system uses.
_FORMS = {
    "tablet": "Tablet", "tablets": "Tablet", "tab": "Tablet", "tabs": "Tablet", "قرص": "Tablet", "اقراص": "Tablet",
    "film coated tablet": "Tablet", "film coated tablets": "Tablet", "f c tab": "Tablet",
    "capsule": "Capsule", "capsules": "Capsule", "cap": "Capsule", "caps": "Capsule", "كبسولة": "Capsule", "كبسول": "Capsule",
    "syrup": "Syrup", "syr": "Syrup", "شراب": "Syrup",
    "suspension": "Suspension", "susp": "Suspension", "معلق": "Suspension",
    "injection": "Injection", "inj": "Injection", "amp": "Injection", "ampoule": "Injection", "vial": "Injection",
    "حقن": "Injection", "امبول": "Injection", "فيال": "Injection",
    "cream": "Cream", "كريم": "Cream", "ointment": "Ointment", "oint": "Ointment", "مرهم": "Ointment",
    "gel": "Gel", "جل": "Gel", "drops": "Drops", "drop": "Drops", "نقط": "Drops", "قطرة": "Drops",
    "suppository": "Suppository", "supp": "Suppository", "تحاميل": "Suppository", "لبوس": "Suppository",
    "sachet": "Sachet", "sachets": "Sachet", "اكياس": "Sachet", "كيس": "Sachet",
    "spray": "Spray", "بخاخ": "Spray", "inhaler": "Inhaler", "solution": "Solution", "محلول": "Solution",
    "lotion": "Lotion", "لوشن": "Lotion", "shampoo": "Shampoo", "شامبو": "Shampoo",
}
_FORMS_FOLDED = {N.name_key(k): v for k, v in _FORMS.items()}


def normalize_form(value: str) -> str:
    text = N.clean_text(value)
    return _FORMS_FOLDED.get(N.name_key(text), text)


@dataclass(frozen=True)
class Issue:
    code: str
    field: str
    message: str
    level: str = "error"  # error rejects the row, warning is reported and the row goes on
    value: str = ""  # the offending value, so a screen in either language can name it

    def as_dict(self) -> dict:
        d = {"code": self.code, "field": self.field, "message": self.message, "level": self.level}
        if self.value:
            d["value"] = self.value
        return d


@dataclass
class CleanRow:
    line: int
    # Only fields the file actually had (and that were not blank) are present.
    data: dict = field(default_factory=dict)
    issues: list = field(default_factory=list)
    columns_present: frozenset = frozenset()

    @property
    def ok(self) -> bool:
        return not any(i.level == "error" for i in self.issues)

    @property
    def warnings(self) -> list:
        return [i for i in self.issues if i.level == "warning"]

    @property
    def errors(self) -> list:
        return [i for i in self.issues if i.level == "error"]

    def label(self) -> str:
        d = self.data
        return d.get("name_en") or d.get("name_ar") or d.get("gtin") or d.get("barcode") or f"row {self.line}"


def _err(row: CleanRow, code: str, fld: str, msg: str, value: str = ""):
    row.issues.append(Issue(code, fld, msg, "error", value))


def _warn(row: CleanRow, code: str, fld: str, msg: str, value: str = ""):
    row.issues.append(Issue(code, fld, msg, "warning", value))


def _money(row: CleanRow, raw, fld: str, allow_zero: bool) -> Optional[Decimal]:
    try:
        d = N.parse_decimal(raw)
    except ValueError:
        _err(row, "bad_number", fld, f"{fld}: '{N.clean_text(raw)}' is not a number.", N.clean_text(raw))
        return None
    if d is None:
        return None
    if d < 0 or (d == 0 and not allow_zero):
        _err(row, "bad_price", fld, f"{fld}: must be {'zero or more' if allow_zero else 'more than zero'}.", str(d))
        return None
    if d > MAX_MONEY:
        _err(row, "price_too_large", fld, f"{fld}: {d} is above the allowed maximum.", str(d))
        return None
    q = d.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if q != d:
        _warn(row, "price_rounded", fld, f"{fld}: {d} rounded to {q}.", str(d))
    return q


def _int(row: CleanRow, raw, fld: str, lo: int, hi: int) -> Optional[int]:
    try:
        v = N.parse_int(raw)
    except ValueError:
        _err(row, "bad_number", fld, f"{fld}: '{N.clean_text(raw)}' is not a whole number.")
        return None
    if v is None:
        return None
    if not lo <= v <= hi:
        _err(row, "out_of_range", fld, f"{fld}: {v} must be between {lo} and {hi}.")
        return None
    return v


def _text_fields(row: CleanRow, v: dict, d: dict) -> None:
    """The free-text columns, cleaned, length-checked, and a single Arabic name put where it belongs."""
    # ---- text fields
    for f in ("name_en", "name_ar", "brand_name", "active_ingredient", "category", "manufacturer", "strength",
              "package_size", "storage_requirements"):
        text = N.clean_text(v.get(f))
        if text:
            if len(text) > MAX_LENGTH[f]:
                _err(row, "too_long", f, f"{f}: {len(text)} characters, the limit is {MAX_LENGTH[f]}.")
            else:
                d[f] = text
    form = N.clean_text(v.get("dosage_form"))
    if form:
        d["dosage_form"] = normalize_form(form)
        if len(d["dosage_form"]) > MAX_LENGTH["dosage_form"]:
            _err(row, "too_long", "dosage_form", "dosage_form: too long.")

    # A single "name" column may hold Arabic text: put it where it belongs.
    en, ar = d.get("name_en", ""), d.get("name_ar", "")  # (a missing second name is filled only when a medicine is created)
    if en and not ar and _ARABIC_LETTERS.search(en) and not _LATIN_LETTERS.search(en):
        d["name_ar"] = d.pop("name_en")
    elif ar and not en and _LATIN_LETTERS.search(ar) and not _ARABIC_LETTERS.search(ar):
        d["name_en"] = d.pop("name_ar")



def _identifiers(row: CleanRow, v: dict, d: dict) -> None:
    """GTIN, barcode and EGS code, with the check-digit rules and the GTIN/barcode agreement check."""
    # ---- identifiers
    gtin_raw = N.code_text(v.get("gtin"))
    barcode_raw = N.code_text(v.get("barcode"))
    egs_raw = N.normalize_egs(v.get("egs_code") or "")
    if gtin_raw:
        if N.is_valid_gtin(gtin_raw):
            d["gtin"] = N.to_gtin14(gtin_raw)
        else:
            _err(row, "bad_gtin", "gtin", f"gtin: '{gtin_raw}' is not a valid GTIN (length or check digit).")
    if barcode_raw:
        if N.is_plausible_barcode(barcode_raw):
            d["barcode"] = barcode_raw
        else:
            _err(row, "bad_barcode", "barcode",
                 f"barcode: '{barcode_raw}' is not usable (3-80 letters/digits; Excel scientific notation like 6.2E+12 loses digits).")
    if egs_raw:
        if N.is_valid_egs(egs_raw):
            d["egs_code"] = egs_raw
        else:
            _err(row, "bad_egs", "egs_code", f"egs_code: '{egs_raw}' does not look like EG-<taxpayer>-<item code>.")
    # A barcode that is itself a valid GTIN is also the GTIN, unless a different GTIN was given.
    if "barcode" in d and "gtin" not in d and d["barcode"].isdigit() and N.is_valid_gtin(d["barcode"]):
        d["gtin"] = N.to_gtin14(d["barcode"])
    if "barcode" in d and "gtin" in d and d["barcode"].isdigit() and N.is_valid_gtin(d["barcode"]) \
            and N.to_gtin14(d["barcode"]) != d["gtin"]:
        _err(row, "gtin_barcode_mismatch", "barcode", "barcode and gtin are both valid codes but they are different products.")



def _numbers(row: CleanRow, v: dict, d: dict) -> None:
    """Prices, pack sizes, the prescription flag and the price-list effective date."""
    # ---- numbers
    if "official_price" in v:
        p = _money(row, v.get("official_price"), "official_price", allow_zero=False)
        if p is not None:
            d["official_price"] = p
    if "old_official_price" in v:
        p = _money(row, v.get("old_official_price"), "old_official_price", allow_zero=True)
        if p is not None:
            d["old_official_price"] = p
    for f in ("purchase_price", "selling_price"):
        if f in v:
            p = _money(row, v.get(f), f, allow_zero=True)
            if p is not None:
                d[f] = p
    if "min_stock" in v:
        n = _int(row, v.get("min_stock"), "min_stock", 0, 1_000_000)
        if n is not None:
            d["min_stock"] = n
    if "strips_per_box" in v:
        n = _int(row, v.get("strips_per_box"), "strips_per_box", 1, 100)
        if n is not None:
            d["strips_per_box"] = n
    if "tablets_per_strip" in v:
        n = _int(row, v.get("tablets_per_strip"), "tablets_per_strip", 1, 1000)
        if n is not None:
            d["tablets_per_strip"] = n
    if "requires_prescription" in v:
        try:
            b = N.parse_bool(v.get("requires_prescription"))
        except ValueError:
            _err(row, "bad_flag", "requires_prescription", "requires_prescription: use yes/no or نعم/لا.")
        else:
            if b is not None:
                d["requires_prescription"] = b
    if "effective_date" in v:
        text = N.clean_text(v.get("effective_date"))
        if text:
            parsed = parse_date(v.get("effective_date"))
            if parsed is None:
                _err(row, "bad_date", "effective_date", f"effective_date: '{text}' is not a date (use YYYY-MM-DD).")
            else:
                d["effective_date"] = parsed



def _row_rules(row: CleanRow, kind: str, d: dict) -> None:
    """What a whole row must have: a name for a catalog row, a price for a price list, an identifier to match on."""
    # ---- row level rules
    has_id = any(k in d for k in ("gtin", "barcode", "egs_code"))
    has_name = "name_en" in d or "name_ar" in d
    if kind == "catalog":
        if not has_name:
            _err(row, "missing_name", "name_en", "A name (English or Arabic) is required.")
        if not has_id and has_name and not any(i.level == "error" for i in row.issues):
            _warn(row, "no_identifier", "barcode", "No barcode, GTIN or EGS code: the row is matched by name, strength, form, pack and maker.")
    else:
        if "official_price" not in d and not any(i.field == "official_price" for i in row.issues):
            _err(row, "missing_price", "official_price", "A public price is required in a price list.")
        if not has_id and not has_name and not any(i.level == "error" for i in row.issues):
            _err(row, "no_identifier", "barcode", "Give a GTIN, barcode, EGS code or a product name to find the medicine.")
    if "selling_price" in d and "official_price" in d and d["selling_price"] > d["official_price"]:
        _warn(row, "selling_above_official", "selling_price",
              f"selling_price {d['selling_price']} is above the official price {d['official_price']}: it will be capped.")


def validate_row(raw: RawRow, kind: str = "catalog") -> CleanRow:
    """kind='catalog'/'eda_catalog' needs a name; kind='price_list' needs a price and any way to find the medicine."""
    if kind == "eda_catalog":
        kind = "catalog"  # EDA registry rows are catalog rows; the registry has no stock columns.
    row = CleanRow(line=raw.line, columns_present=frozenset(raw.values))
    v = raw.values
    d = row.data

    _text_fields(row, v, d)
    _identifiers(row, v, d)
    _numbers(row, v, d)
    # ---- opening stock (catalog import): quantity needs an expiry date, there is no silent default
    if kind == "catalog" and any(f in v for f in ("quantity", "expiry_date", "batch_number")):
        _validate_lot(row, v)

    _row_rules(row, kind, d)
    return row


def _validate_lot(row: CleanRow, v: dict) -> None:
    """quantity + expiry_date (+ batch_number) -> row.data["lot"]. A quantity without an expiry date rejects the row."""
    d = row.data
    qty = _int(row, v.get("quantity"), "quantity", 0, MAX_UNITS) if "quantity" in v else None
    text = N.clean_text(v.get("expiry_date")) if "expiry_date" in v else ""
    expiry = None
    if text:
        expiry = parse_date(v.get("expiry_date"))
        if expiry is None:
            _err(row, "bad_date", "expiry_date", f"expiry_date: '{text}' is not a date (use YYYY-MM-DD or DD/MM/YYYY).")
    batch = N.clean_text(v.get("batch_number")) if "batch_number" in v else ""
    if len(batch) > MAX_LENGTH["batch_number"]:
        _err(row, "too_long", "batch_number", f"batch_number: {len(batch)} characters, the limit is {MAX_LENGTH['batch_number']}.")
        batch = ""
    if any(i.level == "error" and i.field in ("quantity", "expiry_date", "batch_number") for i in row.issues):
        return
    if not qty:
        if expiry or batch:
            _warn(row, "stock_ignored", "quantity", "No quantity on this row: the expiry date and batch number are ignored and no stock is added.")
        return
    # A quantity is stock under a lot, and the lot number is the one printed on the pack: a recall looks stock
    # up by that number, so a row without one would put units on the shelf that a recall of the printed lot
    # cannot find. The row is refused, the same way a row with no expiry date is (#1462).
    missing = False
    if expiry is None:
        _err(row, "missing_expiry", "expiry_date",
             "quantity needs an expiry date (expiry_date). Stock cannot be added without it.")
        missing = True
    if not batch:
        _err(row, "missing_batch", "batch_number",
             "quantity needs a batch number (batch_number): the lot printed on the pack is what a recall looks up.")
        missing = True
    if missing:
        return
    if expiry <= clock.today():
        _warn(row, "expiry_in_past", "expiry_date", f"expiry_date {expiry} has already passed: the stock is stored as expired and cannot be sold.")
    d["lot"] = {"quantity": qty, "expiry_date": expiry, "batch_number": batch}


def parse_date(value):
    """date from a cell: Excel date/datetime, ISO 2026-11-27, 27/11/2026 (day first, the Egyptian order)."""
    import datetime as _dt
    if isinstance(value, _dt.datetime):
        return value.date()
    if isinstance(value, _dt.date):
        return value
    s = N.to_ascii_digits(N.clean_text(value))
    m = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        y, mo, da = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4})", s)
        if not m:
            return None
        da, mo, y = map(int, m.groups())
    try:
        return _dt.date(y, mo, da)
    except ValueError:
        return None


def validate_table(rows: list[RawRow], kind: str, options: ImportOptions) -> list[CleanRow]:
    if len(rows) > options.max_rows:
        raise ValueError("too many rows")
    return [validate_row(r, kind) for r in rows]
