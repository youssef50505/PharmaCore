"""Text and codes as the importer reads them: a cell cleaned and folded to ASCII digits, a code cell turned into text, GS1 check digits, GTIN and EGS validation, and the barcode a product answers to."""

import hashlib
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from decimal import Decimal
from typing import Optional


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


_TASHKEEL = re.compile("[\u064B-\u065F\u0670\u0640]")  # harakat, superscript alef, tatweel


_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


_SPACES = re.compile(r"\s+")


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
