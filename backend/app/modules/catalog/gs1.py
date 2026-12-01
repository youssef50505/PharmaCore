"""GS1 DataMatrix 2D Barcode parser (FNC1, AIM symbology prefixes, parenthesized AIs).

Supports:
  - (01) 14-digit GTIN (+ EAN-13 candidate when leading '0' is stripped)
  - (17) 6-digit YYMMDD expiry date (DD=='00' resolves to last day of month per GS1 spec)
  - (10) Batch/Lot number (variable length up to 20 chars)
  - (21) Serial number (variable length up to 20 chars)
"""
import calendar
import re
from datetime import date
from typing import Optional

from app.core import clock
from app.shared.search import normalize_digits

_FNC1 = "\x1d"
_AIM_PREFIX_RE = re.compile(r"^(?:\]d[0-9]|\]C1|\]c1)")
_PAREN_AI_RE = re.compile(r"\((\d{2,4})\)([^\x1d()]*)")

# GS1 General Specifications fixed-length Application Identifiers (data length excluding the 2-digit AI).
_FIXED_LENGTH_AIS: dict[str, int] = {
    "00": 18,
    "01": 14,
    "02": 14,
    "11": 6,
    "12": 6,
    "13": 6,
    "15": 6,
    "16": 6,
    "17": 6,
    "20": 2,
}

# Variable-length AIs supported during raw FNC1 stream scanning (max chars per GS1 spec).
_VARIABLE_AIS: dict[str, int] = {
    "10": 20,
    "21": 20,
    "22": 20,
    "30": 8,
    "37": 8,
    "240": 30,
    "241": 30,
}


def _parse_gs1_expiry(yymmdd: str) -> Optional[date]:
    """Convert GS1 YYMMDD string to a date. DD=='00' maps to the last day of that month."""
    if not re.fullmatch(r"\d{6}", yymmdd):
        return None
    yy = int(yymmdd[0:2])
    mm = int(yymmdd[2:4])
    dd = int(yymmdd[4:6])
    if mm < 1 or mm > 12:
        return None
    year = 2000 + yy
    _, last_day = calendar.monthrange(year, mm)
    if dd == 0:
        dd = last_day
    elif dd < 1 or dd > last_day:
        return None
    return date(year, mm, dd)


def _looks_like_raw_gs1(body: str, had_prefix: bool) -> bool:
    """Distinguish raw unparenthesized GS1 streams from plain EAN-13/UPC barcodes."""
    if had_prefix or _FNC1 in body:
        return True
    if re.match(r"^01\d{14}", body):
        rest = body[16:]
        if not rest:
            return True
        if rest[:2] in _FIXED_LENGTH_AIS or rest[:2] in _VARIABLE_AIS:
            return True
    return False


def _parse_parenthesized(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    for ai, val in _PAREN_AI_RE.findall(body):
        cleaned = val.strip().rstrip(_FNC1)
        if ai not in fields:
            fields[ai] = cleaned
    return fields


def _parse_raw_stream(body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    i = 0
    n = len(body)
    while i < n:
        while i < n and body[i] == _FNC1:
            i += 1
        if i >= n:
            break
        ai2 = body[i : i + 2]
        ai3 = body[i : i + 3]
        if ai2 in _FIXED_LENGTH_AIS:
            length = _FIXED_LENGTH_AIS[ai2]
            i += 2
            val = body[i : i + length]
            i += len(val)
            if ai2 not in fields:
                fields[ai2] = val.rstrip(_FNC1)
        elif ai2 in _VARIABLE_AIS:
            max_len = _VARIABLE_AIS[ai2]
            i += 2
            gs_pos = body.find(_FNC1, i)
            end = gs_pos if gs_pos != -1 else n
            val = body[i:end][:max_len]
            i = (gs_pos + 1) if gs_pos != -1 else n
            if ai2 not in fields:
                fields[ai2] = val
        elif ai3 in _VARIABLE_AIS:
            max_len = _VARIABLE_AIS[ai3]
            i += 3
            gs_pos = body.find(_FNC1, i)
            end = gs_pos if gs_pos != -1 else n
            val = body[i:end][:max_len]
            i = (gs_pos + 1) if gs_pos != -1 else n
            if ai3 not in fields:
                fields[ai3] = val
        else:
            # Unknown AI in raw stream: skip to next FNC1 or stop safely.
            gs_pos = body.find(_FNC1, i)
            if gs_pos == -1:
                break
            i = gs_pos + 1
    return fields


def parse_gs1_barcode(raw: str) -> dict:
    """Parse a raw scanner string (GS1 DataMatrix 2D or plain 1D barcode).

    Scanners send ASCII digits; a typed or pasted code may carry Arabic-Indic or Persian digits.
    Parsing runs on the ASCII form (same rule as the barcode lookup) so a typed code still parses
    and matches the stored ASCII barcode; `raw` echoes the input as received."""
    original = (raw or "").strip()
    text = normalize_digits(original)
    if not text:
        return {
            "is_gs1": False,
            "raw": "",
            "gtin": "",
            "ean13": "",
            "expiry_date": None,
            "batch_number": "",
            "serial_number": "",
            "is_expired": False,
            "days_to_expiry": None,
        }

    prefix_match = _AIM_PREFIX_RE.match(text)
    had_prefix = bool(prefix_match)
    body = text[prefix_match.end() :] if prefix_match else text
    body = body.lstrip(_FNC1)

    has_parens = bool(_PAREN_AI_RE.search(body))
    if has_parens:
        fields = _parse_parenthesized(body)
        is_gs1 = any(k in fields for k in ("01", "17", "10", "21")) or had_prefix
    elif _looks_like_raw_gs1(body, had_prefix):
        fields = _parse_raw_stream(body)
        is_gs1 = any(k in fields for k in ("01", "17", "10", "21"))
    else:
        fields = {}
        is_gs1 = False

    if not is_gs1:
        return {
            "is_gs1": False,
            "raw": original,
            "gtin": "",
            "ean13": text,
            "expiry_date": None,
            "batch_number": "",
            "serial_number": "",
            "is_expired": False,
            "days_to_expiry": None,
        }

    gtin_raw = re.sub(r"\s+", "", fields.get("01", ""))
    gtin = gtin_raw[:14] if re.fullmatch(r"\d{14}", gtin_raw[:14]) else ""
    ean13 = gtin[1:] if len(gtin) == 14 and gtin.startswith("0") else ""

    exp_obj = _parse_gs1_expiry(fields.get("17", "")[:6])
    today = clock.today()
    expiry_iso = exp_obj.isoformat() if exp_obj else None
    days_to_expiry = (exp_obj - today).days if exp_obj else None
    is_expired = bool(exp_obj is not None and exp_obj <= today)

    batch_number = fields.get("10", "")[:20].strip()
    serial_number = fields.get("21", "")[:20].strip()

    return {
        "is_gs1": True,
        "raw": original,
        "gtin": gtin,
        "ean13": ean13,
        "expiry_date": expiry_iso,
        "batch_number": batch_number,
        "serial_number": serial_number,
        "is_expired": is_expired,
        "days_to_expiry": days_to_expiry,
    }
