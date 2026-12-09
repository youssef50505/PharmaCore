"""Pure helpers: text, Arabic, numbers, booleans, GTIN and EGS codes. No database, no I/O."""
import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Optional
from decimal import Decimal
from app.modules.catalog.importing.codes import (  # noqa: F401  (moved out; these names stay importable here)
    _ARABIC_DIGITS,
    _TASHKEEL,
    _ALEF,
    _SPACES,
    _INVISIBLE,
    clean_text,
    to_ascii_digits,
    code_text,
    gs1_check_digit,
    is_valid_gtin,
    to_gtin14,
    _EGS,
    normalize_egs,
    is_valid_egs,
    _BARCODE_OK,
    is_plausible_barcode,
    internal_barcode,
    gtin_to_barcode,
    effective_gtin
)

_NON_ALNUM = re.compile(r"[^0-9a-z\u0621-\u064A]+")

def normalize_header(h) -> str:
    """Header key: lowercase, Arabic folded, digits ascii, punctuation and underscores read as spaces."""
    s = to_ascii_digits(clean_text(h)).lower()
    s = _TASHKEEL.sub("", s).translate(_ALEF)
    s = re.sub(r"[_\-./:()\[\]]+", " ", s)
    return _SPACES.sub(" ", s).strip()

def fold_arabic(s: str) -> str:
    return _TASHKEEL.sub("", s).translate(_ALEF)

_STRENGTH_UNITS = re.compile(r"(\d)\s*(mg|mcg|ug|g|gm|ml|iu|%|مجم|جم|مل)\b")

def normalize_strength(value: str) -> str:
    """'500 MG' and '500mg' read the same: lowercase, no space between number and unit."""
    s = to_ascii_digits(clean_text(value)).lower()
    s = s.replace("٫", ".").replace("،", ",")
    s = _STRENGTH_UNITS.sub(lambda m: m.group(1) + {"gm": "g", "ug": "mcg", "مجم": "mg", "جم": "g", "مل": "ml"}.get(m.group(2), m.group(2)), s)
    return _SPACES.sub(" ", s).strip()

def name_key(value: str) -> str:
    """Comparison key for a product name: case, spaces, punctuation, Arabic spelling variants and digits folded."""
    s = fold_arabic(to_ascii_digits(clean_text(value)).lower())
    return _NON_ALNUM.sub("", s)

def product_key(name_en: str, name_ar: str, strength: str, dosage_form: str, package_size: str, manufacturer: str) -> str:
    """Identity of a product when no identifier decides it: name (English, else Arabic), strength, form, pack, maker.

    Empty parts are part of the key on purpose: 'Panadol' with no strength is not 'Panadol 500mg'."""
    name = name_key(name_en) or name_key(name_ar)
    if not name:
        return ""
    return "|".join([name, name_key(normalize_strength(strength)), name_key(dosage_form), name_key(package_size), name_key(manufacturer)])

# ---- numbers ---------------------------------------------------------------------------------------------

_MONEY_OK = re.compile(r"^\d+(\.\d+)?$")

def parse_decimal(value) -> Optional[Decimal]:
    """Decimal from a cell. Accepts 12.5, '12,50', '1,250.75', '١٢٫٥', 'EGP 12.5', 12.5 (float from Excel).
    Returns None for blank. Raises ValueError for text that is not a number."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("not a number")
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("not a number")
        return Decimal(repr(value))
    s = to_ascii_digits(clean_text(value))
    if not s:
        return None
    s = re.sub(r"(?i)\b(egp|le|l\.e\.?|جنيه|ج\.م)\b|£", "", s).replace("٫", ".").replace("٬", ",").strip()
    if not s:
        return None
    s = s.replace(" ", "")
    neg = s.startswith("-")
    s = s.lstrip("+-")
    if "," in s and "." in s:
        # the last separator is the decimal one
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        if len(tail) == 3 and head and "," not in head and head.isdigit() and len(head) <= 3:
            s = head + tail        # 1,250 is one thousand two hundred fifty
        elif "," in head:
            s = s.replace(",", "")
        else:
            s = head + "." + tail  # 12,50 is twelve and a half
    if not _MONEY_OK.match(s):
        raise ValueError("not a number")
    try:
        d = Decimal(s)
    except InvalidOperation:
        raise ValueError("not a number")
    return -d if neg else d

def parse_int(value) -> Optional[int]:
    d = parse_decimal(value)
    if d is None:
        return None
    if d != d.to_integral_value():
        raise ValueError("not a whole number")
    return int(d)

_TRUE = {"1", "true", "yes", "y", "t", "x", "rx", "نعم", "ايوه", "ايوة", "اه", "بروشتة", "بروشته", "صح"}
_FALSE = {"0", "false", "no", "n", "f", "", "لا", "لأ", "otc", "خطأ", "غلط"}

def parse_bool(value) -> Optional[bool]:
    """True/False for the usual spellings in English and Arabic. None for blank. ValueError for anything else."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    s = fold_arabic(to_ascii_digits(clean_text(value)).lower())
    if s == "":
        return None
    if s in {fold_arabic(t) for t in _TRUE}:
        return True
    if s in {fold_arabic(t) for t in _FALSE}:
        return False
    raise ValueError("not yes/no")

# ---- codes -----------------------------------------------------------------------------------------------
