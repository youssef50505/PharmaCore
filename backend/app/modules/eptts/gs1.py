"""Parse the GS1 DataMatrix on an Egyptian medicine pack (EPTTS).

Encoded elements (EDA technical FAQ v3, section 5): (01) GTIN-14, (21) serial, (17) expiry YYMMDD,
(10) batch. Serial and batch are variable length, so FNC1 / GS (ASCII 29) follows them unless they
are last. Scanners differ in what they send: raw GS characters, the symbology prefix `]d2`, or text
with the AIs written in parentheses (the human readable form). All three are accepted.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date
from typing import Optional

from app.core import clock
from app.shared.search import normalize_digits

GS = "\x1d"
FIXED = {"01": 14, "17": 6}
VARIABLE_MAX = {"21": 20, "10": 20}
SYMBOLOGY_PREFIXES = ("]d2", "]D2", "]Q3")
_HRI = re.compile(r"\(([0-9]{2})\)([^(]*)")  # \d would match Unicode digits; AIs are ASCII


class Gs1Error(ValueError):
    pass


@dataclass(frozen=True)
class PackCode:
    gtin: str
    serial: str
    expiry: date
    batch: str

    @property
    def key(self) -> str:
        """Unique per pack: the GTIN with the serial. EDA forbids serial reuse for a GTIN."""
        return f"{self.gtin}:{self.serial}"


def gtin_check_digit_ok(gtin: str) -> bool:
    # isdigit/int() accept every Unicode decimal script (Devanagari, ...): only ASCII digits are a GTIN.
    if len(gtin) != 14 or not gtin.isascii() or not gtin.isdigit():
        return False
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(gtin[:13]))
    return (10 - total % 10) % 10 == int(gtin[13])


def expiry_from_yymmdd(text: str) -> date:
    """GS1 rule: day 00 means the last day of the month. EDA uses the last day when only month/year is known."""
    if len(text) != 6 or not text.isascii() or not text.isdigit():
        raise Gs1Error("expiry must be 6 digits (YYMMDD)")
    year, month, day = 2000 + int(text[:2]), int(text[2:4]), int(text[4:])
    if not 1 <= month <= 12:
        raise Gs1Error("expiry month is not valid")
    last = calendar.monthrange(year, month)[1]
    if day == 0:
        day = last
    if day > last:
        raise Gs1Error("expiry day is not valid")
    return date(year, month, day)


def _fields_from_hri(text: str) -> dict[str, str]:
    found = {ai: value.strip() for ai, value in _HRI.findall(text)}
    if not found:
        raise Gs1Error("no application identifiers found")
    return found


def _fields_from_raw(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    i = 0
    while i < len(text):
        ai = text[i : i + 2]
        i += 2
        if ai in FIXED:
            n = FIXED[ai]
            out[ai] = text[i : i + n]
            i += n
        elif ai in VARIABLE_MAX:
            end = text.find(GS, i)
            end = len(text) if end == -1 else end
            out[ai] = text[i:end]
            i = end + 1
        else:
            raise Gs1Error(f"unsupported application identifier {ai!r}")
    return out


def public_reason(exc: Exception) -> str:
    """The cashier-safe sentence from one of our own validation errors (Gs1Error / ValueError raised with a
    fixed message). Exception text never crosses into a response any other way: anything unexpected becomes a
    generic reason, and the full detail stays server-side."""
    if isinstance(exc, (Gs1Error, ValueError)) and exc.args and isinstance(exc.args[0], str):
        return exc.args[0]
    return "invalid pack data"


def parse_scan(scan: str) -> "tuple[PackCode | None, str | None]":
    """Cashier-facing parse: (code, None) on success, (None, reason) on an unreadable scan.
    The reason is one of our fixed sentences, so the API never returns raw exception text."""
    try:
        return parse(scan), None
    except Gs1Error as exc:
        return None, public_reason(exc)


def parse(scan: str) -> PackCode:
    """Return the pack identity or raise Gs1Error with a reason the cashier can read."""
    # A cashier typing the human-readable form on an Arabic keyboard produces Arabic-Indic digits;
    # normalize them (and Persian) so the same pack always parses to the same ASCII identity -
    # the double-sale guard matches GTIN and serial as stored strings.
    text = normalize_digits(scan or "").strip("\r\n\t ")
    for prefix in SYMBOLOGY_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):]
    if not text:
        raise Gs1Error("empty scan")
    fields = _fields_from_hri(text) if text.startswith("(") else _fields_from_raw(text)
    missing = [ai for ai in ("01", "21", "17", "10") if not fields.get(ai)]
    if missing:
        raise Gs1Error("missing: " + ", ".join(f"({ai})" for ai in missing))
    gtin = fields["01"]
    if not gtin_check_digit_ok(gtin):
        raise Gs1Error("GTIN check digit is wrong")
    for ai, limit in VARIABLE_MAX.items():
        if len(fields[ai]) > limit:
            raise Gs1Error(f"({ai}) is longer than {limit} characters")
    return PackCode(gtin=gtin, serial=fields["21"], expiry=expiry_from_yymmdd(fields["17"]), batch=fields["10"])


def expiry_problem(code: PackCode, today: Optional[date] = None) -> str:
    """Empty when the pack can be sold. A pack is expired ON its expiry date: the rest of PharmaCore
    (catalogue sellable batches, GS1 is_expired, the POS scan block) all use expiry <= today, and the
    conservative reading keeps a same-day-expiry pack off the counter."""
    today = today or clock.today()
    return "pack is expired" if code.expiry <= today else ""
