"""Customers / suppliers migration import: CSV (UTF-8 or Windows Arabic cp1256) or XLSX.

Mirrors the catalog import contract: a preview writes nothing, apply writes only the file whose
SHA-256 was previewed, and every row reports a bilingual (EN/AR) outcome. Duplicates are skipped,
never merged: a customer with the same phone, or a supplier with the same name, is reported as
"existing" and left untouched.
"""
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from app.modules.customers.customers_service import phone_key
from app.shared.tabular_import import (  # noqa: F401  (the reader moved to shared; these names stay importable here)
    MAX_FILE_BYTES,
    FileProblem,
    RawRow,
    alias_to_field,
    file_sha256,
)
from app.shared.tabular_import import read_table as read_raw_table

MAX_ROWS = 50_000

MAX_LEN = {
    "name_en": 140, "name_ar": 140, "contact_person": 120, "phone": 40, "email": 120,
    "address": 255, "tax_id": 60, "payment_terms": 80, "allergies": 255, "chronic_conditions": 255,
}

# canonical field -> accepted header spellings (normalized: lowercased, digits ascii, spaces collapsed)
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "name_en": ("name en", "name_en", "name", "english name", "customer name", "supplier name",
                "الاسم الانجليزي", "اسم العميل انجليزي", "اسم المورد انجليزي"),
    "name_ar": ("name ar", "name_ar", "arabic name", "الاسم", "الاسم العربي", "الاسم بالعربي",
                "اسم العميل", "اسم المورد"),
    "contact_person": ("contact person", "contact_person", "contact", "مسؤول التواصل", "جهة الاتصال"),
    "phone": ("phone", "mobile", "telephone", "tel", "phone number", "mobile number",
              "رقم الهاتف", "الهاتف", "التليفون", "الموبايل", "رقم الموبايل", "تليفون"),
    "email": ("email", "e-mail", "mail", "البريد الالكتروني", "الايميل", "الإيميل"),
    "address": ("address", "العنوان"),
    "tax_id": ("tax id", "tax_id", "tax number", "vat number", "الرقم الضريبي", "التسجيل الضريبي"),
    "payment_terms": ("payment terms", "payment_terms", "terms", "شروط الدفع"),
    "allergies": ("allergies", "الحساسية"),
    "chronic_conditions": ("chronic conditions", "chronic_conditions", "chronic", "الامراض المزمنة", "الأمراض المزمنة"),
    "notes": ("notes", "note", "ملاحظات"),
    # the credit limit a migrated card had in the old system (#1713); owner only, like the customer form
    "credit_limit": ("credit limit", "credit_limit", "credit", "limit", "حد الائتمان", "حد ائتمان"),
}

_ARABIC_INDIC = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize_digits(text: str) -> str:
    return (text or "").translate(_ARABIC_INDIC)


def normalize_header(text: Any) -> str:
    t = normalize_digits(str(text or "")).strip().lower()
    return " ".join(t.replace("_", " ").split())


_ALIAS_TO_FIELD: dict[str, str] = alias_to_field(HEADER_ALIASES, normalize_header)


def clean_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


_WORDING = {
    "bad_encoding": "The file is not UTF-8 or Windows Arabic (cp1256). Save it as CSV UTF-8 from Excel.",
    "unreadable_csv": "Could not read the file as CSV.",
    "no_header": "Could not find a header row. Use column names such as name, phone, address.",
    "old_excel": "Old .xls files are not supported. In Excel choose Save As > .xlsx or CSV UTF-8.",
    "unsupported_type": "Upload a .csv or .xlsx file.",
    "empty_file": "The file is empty.",
    "too_large": "The file is larger than {mb} MB.",
    "too_many_rows": "The file has more than {max_rows} rows. Split it into smaller files.",
    "bad_xlsx": "The file is not a valid .xlsx workbook.",
    "empty_workbook": "The workbook has no sheets.",
    "no_rows": "The file has a header but no data rows.",
}


@dataclass
class Table:
    rows: list[RawRow] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    ignored_headers: list[str] = field(default_factory=list)
    sha256: str = ""


def read_table(data: bytes, filename: str) -> Table:
    """Parse the upload. Blank rows are skipped; `line` is the row number the user sees in Excel."""
    return read_raw_table(data, filename, aliases=_ALIAS_TO_FIELD, normalize_header=normalize_header,
                          clean=clean_text, wording=_WORDING, max_rows=MAX_ROWS, with_kind=False, table_cls=Table)


def clean_phone(raw: Any) -> str:
    """Arabic-Indic digits become ASCII; spaces/dashes are dropped. Lookup keys must be ASCII (see the PIN/phone class)."""
    return normalize_digits(clean_text(raw)).replace(" ", "").replace("-", "").replace("(", "").replace(")", "")


def restore_mobile_zero(phone: str) -> tuple[str, bool]:
    """Put back the leading zero Excel drops when a mobile is stored as a number.

    A pharmacist exporting the old system's sheet gets 01012345678 as 1012345678, and a customer stored
    that way can never be reached by a refill reminder or found by typing the real number.
    """
    if re.fullmatch(r"1[0125]\d{8}", phone):
        return "0" + phone, True
    return phone, False


@dataclass
class RowOutcome:
    line: int
    action: str          # create | existing | error
    message_en: str = ""
    message_ar: str = ""
    name: str = ""


def plan_rows(kind: str, table: Table, existing_phones: set[str], existing_names: set[str],
              may_set_credit_limit: bool = True) -> tuple[list[RowOutcome], list[dict]]:
    """Per-row plan against the database state. `existing_names` is lowercase-trimmed names (en and ar mixed)."""
    outcomes: list[RowOutcome] = []
    to_create: list[dict] = []
    seen_phones: set[str] = set()
    seen_names: set[str] = set()
    for row in table.rows:
        v = {f: clean_text(raw) for f, raw in row.values.items()}
        name_en, name_ar = v.get("name_en", ""), v.get("name_ar", "")
        if not name_en and not name_ar:
            outcomes.append(RowOutcome(row.line, "error", "The row has no name.", "السطر بدون اسم."))
            continue
        # one-sided names are completed from the other side so both display languages work
        if not name_en:
            name_en = name_ar
        if not name_ar:
            name_ar = name_en
        outcome = _too_long(kind, v, name_en, name_ar, row.line)
        if outcome is not None:
            outcomes.append(outcome)
            continue
        outcome, phone, zero_restored = _phone_for_row(kind, v, row.line)
        if outcome is not None:
            outcomes.append(outcome)
            continue
        outcome, credit_limit = _credit_limit_for_row(kind, v, row.line, may_set_credit_limit)
        if outcome is not None:
            outcomes.append(outcome)
            continue
        # compare the number itself: a stored "0100 123 4567" or "+201012345678" is the same line as 01001234567
        phone_id = phone_key(phone)
        name_key = " ".join(name_en.lower().split())
        name_key_ar = " ".join(name_ar.lower().split())
        if kind == "customers" and (phone_id in existing_phones or phone_id in seen_phones):
            outcomes.append(RowOutcome(row.line, "existing", f"Phone {phone} already exists; left untouched.",
                                       f"رقم {phone} موجود بالفعل؛ تُرك كما هو.", name_en))
            continue
        if kind == "suppliers" and (name_key in existing_names or name_key_ar in existing_names
                                    or name_key in seen_names or name_key_ar in seen_names):
            outcomes.append(RowOutcome(row.line, "existing", "A supplier with this name already exists; left untouched.",
                                       f"يوجد مورد بهذا الاسم بالفعل؛ تُرك كما هو.", name_en))
            continue
        seen_phones.add(phone_id)
        seen_names.update((name_key, name_key_ar))
        to_create.append(_record_for_row(kind, v, name_en, name_ar, phone, credit_limit))
        if zero_restored:
            outcomes.append(RowOutcome(
                row.line, "create",
                f"The number had no leading zero (Excel drops it); it is saved as {phone}.",
                f"الرقم كان ناقص الصفر (إكسل بيرميه)؛ هيتحفظ {phone}.", name_en))
        else:
            outcomes.append(RowOutcome(row.line, "create", "", "", name_en))
    return outcomes, to_create


def _too_long(kind: str, v: dict, name_en: str, name_ar: str, line: int):
    """The error for the first field the file spells past its column, or None when every field fits."""
    name_limit = 140 if kind == "customers" else 150
    checked = {"name_en": name_en, "name_ar": name_ar, "contact_person": v.get("contact_person", ""), "email": v.get("email", ""),
               "address": v.get("address", ""), "tax_id": v.get("tax_id", ""), "payment_terms": v.get("payment_terms", "")}
    long_field = next((f for f, text in checked.items() if len(text) > (name_limit if f.startswith("name_") else MAX_LEN.get(f, 255))), None)
    if not long_field:
        return None
    lim = name_limit if long_field.startswith("name_") else MAX_LEN[long_field]
    return RowOutcome(line, "error", f"{long_field} is longer than {lim} characters.",
                      f"{long_field} أطول من {lim} حرفًا.")


def _phone_for_row(kind: str, v: dict, line: int):
    """The phone the row would be saved with, or the error that stops it. Returns (outcome, phone, zero_restored)."""
    phone = clean_phone(v.get("phone", ""))
    phone, zero_restored = restore_mobile_zero(phone) if kind == "customers" else (phone, False)
    if kind == "customers" and not phone:
        return RowOutcome(line, "error", "A customer needs a phone number.", "العميل يحتاج رقم هاتف."), "", False
    if kind == "customers" and not re.fullmatch(r"\+?\d{4,40}", phone):  # the same shape the customer form accepts
        return RowOutcome(line, "error", "The phone number must be digits only (at least 4, a leading + is fine).",
                          "رقم الهاتف لازم يكون أرقام بس (4 على الأقل، ويجوز + في الأول)."), "", False
    if phone and len(phone) > MAX_LEN["phone"]:
        return RowOutcome(line, "error", "The phone number is too long.", "رقم الهاتف طويل جدًا."), "", False
    return None, phone, zero_restored


def _credit_limit_for_row(kind: str, v: dict, line: int, may_set: bool):
    """The limit the row carries, or the error that stops it. Returns (outcome, amount or None).

    A limit is the owner's to set, on this path as on the customer form: a pharmacist importing a sheet cannot hand
    a customer credit the owner never allowed (#1713). An empty cell is no limit, not zero."""
    raw = clean_text(v.get("credit_limit", ""))
    if kind != "customers" or raw == "":
        return None, None
    if not may_set:
        return RowOutcome(line, "error", "Only the owner may set a customer credit limit.",
                          "حد الائتمان بيتحدد من المالك بس."), None
    try:
        amount = float(normalize_digits(raw).replace(",", ""))
    except ValueError:
        return RowOutcome(line, "error", "The credit limit must be a number.",
                          "حد الائتمان لازم يكون رقم."), None
    if amount < 0 or amount > 100_000_000:
        return RowOutcome(line, "error", "The credit limit must be between 0 and 100,000,000.",
                          "حد الائتمان لازم يكون بين 0 و100,000,000."), None
    return None, round(amount, 2)


def _record_for_row(kind: str, v: dict, name_en: str, name_ar: str, phone: str, credit_limit=None) -> dict:
    """The record this row would create: the shared fields, then the ones only this kind keeps."""
    rec = {"name_en": name_en, "name_ar": name_ar, "phone": phone}
    for f in ("email", "address", "notes"):
        if v.get(f):
            rec[f] = v[f]
    if kind == "customers":
        for f in ("allergies", "chronic_conditions"):
            if v.get(f):
                rec[f] = v[f]
        if credit_limit is not None:
            rec["credit_limit"] = credit_limit
    else:
        for f in ("contact_person", "tax_id", "payment_terms"):
            if v.get(f):
                rec[f] = v[f]
    return rec
