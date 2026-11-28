"""Pure helpers: text, Arabic, numbers, booleans, GTIN and EGS codes. No database, no I/O."""
import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Optional

_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_TASHKEEL = re.compile("[\u064B-\u065F\u0670\u0640]")  # harakat, superscript alef, tatweel
_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_SPACES = re.compile(r"\s+")
_NON_ALNUM = re.compile(r"[^0-9a-z\u0621-\u064A]+")
_INVISIBLE = re.compile("[\u200b\u200c\u200d\u200e\u200f\u202a-\u202e\u2060\ufeff\u00a0]")


def clean_text(value) -> str:
    """Display text: strings only, invisible characters removed, spaces collapsed. None and NaN become ''."""
    if value is None:
        return ""
    if isinstance(value, float) and value != value:
        return ""
    s = unicodedata.normalize("NFC", str(value))
    s = _INVISIBLE.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def to_ascii_digits(s: str) -> str:
    return s.translate(_ARABIC_DIGITS)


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

def code_text(value) -> str:
    """A code cell as text. Excel stores 6223000123456 as the float 6223000123456.0: that becomes '6223000123456'.
    Scientific notation (6.22E+12) means Excel already destroyed digits: returned unchanged so validation rejects it."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:
            return ""
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return repr(value)
    return to_ascii_digits(clean_text(value))


def gs1_check_digit(body: str) -> int:
    """GS1 check digit for the digits before it (works for GTIN-8/12/13/14)."""
    total = 0
    for i, ch in enumerate(reversed(body)):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return (10 - total % 10) % 10


def is_valid_gtin(code: str) -> bool:
    return code.isdigit() and len(code) in (8, 12, 13, 14) and gs1_check_digit(code[:-1]) == int(code[-1])


def to_gtin14(code: str) -> str:
    """Canonical GTIN: 14 digits, left-padded with zeros. Caller checks validity first."""
    return code.zfill(14)


_EGS = re.compile(r"^EG-\d{3,12}-[A-Za-z0-9._\-]{1,40}$")


def normalize_egs(code: str) -> str:
    return clean_text(code).upper().replace(" ", "")


def is_valid_egs(code: str) -> bool:
    return bool(_EGS.match(code))


_BARCODE_OK = re.compile(r"^[A-Za-z0-9\-_.]{3,80}$")


def is_plausible_barcode(code: str) -> bool:
    return bool(_BARCODE_OK.match(code)) and not re.search(r"[eE]\+\d", code)


def internal_barcode(seed: str, attempt: int = 0) -> str:
    """In-store EAN-13 (GS1 restricted-circulation prefix 2x): never collides with a manufacturer GTIN.
    Deterministic from the seed so a re-import of the same file gives the same code."""
    h = hashlib.sha256(f"{seed}#{attempt}".encode()).hexdigest()
    body = "2" + str(int(h, 16) % 10**11).zfill(11)
    return body + str(gs1_check_digit(body))


def gtin_to_barcode(gtin14: str) -> str:
    """The shortest standard barcode of a 14-digit GTIN: EAN-13 when it starts with 0, EAN-8 when it starts with 000000."""
    if gtin14.startswith("000000"):
        return gtin14[6:]
    if gtin14.startswith("0"):
        return gtin14[1:]
    return gtin14


def effective_gtin(gtin: str, barcode: str) -> str:
    """The GTIN-14 a product answers to: its own GTIN, else its barcode when that is a valid GTIN, else ''."""
    if gtin:
        return gtin
    if barcode and barcode.isdigit() and is_valid_gtin(barcode):
        return to_gtin14(barcode)
    return ""
