"""Validation for system settings. A bad value here can break sales (wallet fee) or hide alerts, so
every known key is checked before anything is saved. Unknown keys stay allowed (other pages store
their own flags) but must have a safe name and a bounded size."""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Callable

MAX_KEYS = 60
MAX_VALUE_LEN = 400_000  # the receipt logo is a data URL


def _text(max_len: int, required: bool = False) -> Callable[[str], str]:
    def check(v: str) -> str:
        v = v.strip()
        if required and not v:
            raise ValueError("cannot be empty")
        if len(v) > max_len:
            raise ValueError(f"is too long (max {max_len} characters)")
        return v
    return check


def _int(lo: int, hi: int) -> Callable[[str], str]:
    def check(v: str) -> str:
        v = v.strip()
        if not re.fullmatch(r"\d+", v):
            raise ValueError("must be a whole number")
        n = int(v)
        if not lo <= n <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return str(n)
    return check


def _decimal(lo: Decimal, hi: Decimal) -> Callable[[str], str]:
    def check(v: str) -> str:
        v = v.strip()
        try:
            d = Decimal(v)
        except InvalidOperation:
            raise ValueError("must be a number")
        if not d.is_finite() or not lo <= d <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return format(d.normalize(), "f")
    return check


def _choice(*options: str) -> Callable[[str], str]:
    def check(v: str) -> str:
        v = v.strip()
        if v not in options:
            raise ValueError("must be one of: " + ", ".join(options))
        return v
    return check


_flag = _choice("0", "1")


def _bracket_list(v: str) -> list:
    """The bracket rows as stored: a JSON list of at most 20 of them."""
    v = v.strip()
    if not v:
        return []
    try:
        rows = json.loads(v)
    except ValueError:
        raise ValueError("must be a JSON list of tax brackets")
    if not isinstance(rows, list) or len(rows) > 20:
        raise ValueError("must be a JSON list of up to 20 brackets")
    return rows


def _bracket_pct(r: dict) -> Decimal:
    """One bracket's rate: a finite number from 0 to 100."""
    try:
        pct = Decimal(str(r.get("pct")))
    except InvalidOperation:
        raise ValueError("bracket pct must be a number")
    if not pct.is_finite() or not Decimal("0") <= pct <= Decimal("100"):
        raise ValueError("bracket pct must be between 0 and 100")
    return pct


def _bracket_upper(r: dict, i: int, rows: list, last: Decimal) -> Decimal | None:
    """Where one bracket ends: above the previous one, at most 100000000, and only the last row may be open."""
    up_to = r.get("up_to")
    if up_to is None:
        if i != len(rows) - 1:
            raise ValueError("only the last bracket can be open-ended (up_to null)")
        return None
    try:
        upper = Decimal(str(up_to))
    except InvalidOperation:
        raise ValueError("bracket up_to must be a number or null")
    if not upper.is_finite() or not Decimal("0") < upper <= Decimal("100000000"):
        raise ValueError("bracket up_to must be between 0 and 100000000")
    if upper <= last:
        raise ValueError("brackets must ascend")
    return upper


def _bracket_out(upper: Decimal | None, pct: Decimal) -> dict:
    """One bracket as it is stored back: plain decimals, never an exponent."""
    return {"up_to": (format(upper.normalize(), "f") if upper is not None else None), "pct": format(pct.normalize(), "f")}


def _brackets(v: str) -> str:
    """Monthly income-tax brackets as JSON: [{"up_to": number|null, "pct": 0-100}], ascending, last open-ended."""
    rows = _bracket_list(v)
    out = []
    last = Decimal("0")
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise ValueError("each bracket must be an object")
        pct = _bracket_pct(r)
        upper = _bracket_upper(r, i, rows, last)
        if upper is not None:
            last = upper
        out.append(_bracket_out(upper, pct))
    if out and out[-1]["up_to"] is not None:
        raise ValueError("the last bracket must be open-ended (up_to null)")
    return json.dumps(out, separators=(",", ":"))

def _logo(value: str) -> str:
    """The receipt logo: an image data URL or empty. Length is already capped by MAX_VALUE_LEN before this runs."""
    v = value.strip()
    if v and not v.startswith("data:image/"):
        raise ValueError("must be an image data URL or empty")
    return v


VALIDATORS: dict[str, Callable[[str], str]] = {
    "pharmacy_name_en": _text(120, required=True),
    "pharmacy_name_ar": _text(120, required=True),
    "phone": _text(30),
    "tax_number": _text(40),
    # ETA e-invoice. `einvoice_config.py` reads every one of these, so the closed whitelist has to know them: without
    # them the settings screen answers 422 and the payload can never become ready (caught by #2110's CI).
    "eta_enabled": _choice("true", "false"),
    "eta_rin": _text(20),  # the ETA registration number; the payload builder is the one that checks its 9 digits
    "eta_start_at": _text(32),  # the date the shop started issuing e-invoices
    "eta_pos_serial": _text(60),
    "eta_branch_code": _text(20),
    "eta_branch_governorate": _text(60),
    "eta_branch_region_city": _text(100),
    "eta_branch_street": _text(200),
    "eta_branch_building": _text(20),
    "eta_branch_postal_code": _text(20),
    "eta_activity_code": _text(20),
    "eta_sale_receipt_type": _text(20),
    "eta_return_receipt_type": _text(20),
    "receipt_footer_en": _text(300),
    "receipt_footer_ar": _text(300),
    "near_expiry_days": _int(1, 365),
    # The one limit on how far a selling price may move in one edit, on the medicine form and on the catalogue
    # import alike (#1969, #1973). 25% unless the owner sets another.
    "max_price_change_pct": _int(1, 1000),
    "po_approval_limit": _decimal(Decimal("0"), Decimal("100000000")),  # 0 = no approval step
    # a manual stock increase over this percent of the quantity on hand needs the owner (#1972). No default: unset or
    # 0 means no limit, and the guard only starts once the owner writes a number here.
    "stock_increase_limit_pct": _decimal(Decimal("0"), Decimal("1000")),
    "stocktake_approval_value": _decimal(Decimal("0"), Decimal("100000000")),  # EGP at cost, 0 = no value limit
    "stocktake_approval_pct": _decimal(Decimal("0"), Decimal("100")),  # % of the counted stock value, 0 = no percent limit
    "default_min_stock": _int(0, 100000),
    "auto_logout_minutes": _int(5, 1440),
    # The batch-price policy is retired (#2347): it was half-built - the till read a lot's own price while the
    # return, the held cart and the price guard did not - and a setting an owner can choose and trust has to be
    # whole. The key stays because the settings screen sends the object it was given, and a database that still
    # carries `batch_price` is read as `default_price` (shared.services.get_settings_dict), so the till cannot
    # charge a lot price behind a screen that no longer offers the choice.
    "pricing_policy": _choice("default_price"),
    "default_language": _choice("en", "ar"),
    "currency": _text(5, required=True),
    "currency_symbol_ar": _text(10, required=True),
    "wallet_fee_pct": _decimal(Decimal("0"), Decimal("100")),
    "tax_rate": _decimal(Decimal("0"), Decimal("100")),
    "pharmacy_logo": _logo,  # an image data URL; the UI writes it, so the whitelist must know it
    "attendance_auto_checkout": _choice("true", "false"),
    "attendance_auto_checkout_grace_min": _int(0, 240),
    "working_hours": _text(60),
    "shift_difference_threshold": _decimal(Decimal("0"), Decimal("1000000")),
    "assistant_can_purchase": _choice("true", "false"),
    "cash_out_approval_threshold": _decimal(Decimal("0"), Decimal("1000000")),
    "held_invoice_ttl_hours": _int(1, 168),  # how long a cart parked at the till waits before it drops off the list
    "alert_low_stock": _flag,
    "alert_expiry": _flag,
    "alert_payables": _flag,
    "alert_shift_difference": _flag,
    "alert_opening_stock": _flag,
    "clinical_alerts_enabled": _flag,
    # Payroll and scheduled backups read these; a negative divisor or a text value used to slip through.
    "payroll_hours_divisor": _decimal(Decimal("1"), Decimal("744")),
    # Statutory payroll deductions (issue 241): owner-entered legal rates; everything 0/empty deducts nothing
    "payroll_insurance_employee_pct": _decimal(Decimal("0"), Decimal("100")),
    "payroll_insurance_employer_pct": _decimal(Decimal("0"), Decimal("100")),
    "payroll_insurance_floor": _decimal(Decimal("0"), Decimal("100000000")),
    "payroll_insurance_ceiling": _decimal(Decimal("0"), Decimal("100000000")),  # 0 = no ceiling
    "payroll_tax_exempt_monthly": _decimal(Decimal("0"), Decimal("100000000")),
    "payroll_tax_brackets": _brackets,
    "overtime_multiplier_day": _decimal(Decimal("0"), Decimal("10")),
    "overtime_multiplier_night": _decimal(Decimal("0"), Decimal("10")),
    "backup_auto_enabled": _choice("true", "false"),
    "backup_interval_hours": _decimal(Decimal("0"), Decimal("8760")),
    "backup_keep_last": _int(1, 1000),
    # Optional second copy of every backup (external drive or LAN path to a second PC). Empty = off.
    "backup_second_dir": _text(500),
    # Shared single-device mode (docs/shared-device-sessions-contract.md)
    "shared_device_mode": _choice("true", "false"),
    "session_pin_required": _choice("true", "false"),
    "session_idle_lock_minutes": _int(1, 120),
    "session_idle_grace_minutes": _int(0, 30),
    "session_max_hours": _int(1, 24),
}

_KEY = re.compile(r"^[a-z0-9_]{1,60}$")
_HIDE = {"pharmacy_logo"}  # too big to write into the audit trail


def validate_settings(incoming: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    """Returns (clean values, errors by key)."""
    clean: dict[str, str] = {}
    errors: dict[str, str] = {}
    if len(incoming) > MAX_KEYS:
        return {}, {"_": f"too many settings in one request (max {MAX_KEYS})"}
    for key, raw in incoming.items():
        value = "" if raw is None else str(raw)
        if not _KEY.match(key):
            errors[key] = "invalid setting name"
            continue
        if len(value) > MAX_VALUE_LEN:
            errors[key] = "value is too large"
            continue
        check = VALIDATORS.get(key)
        if check is None:
            # An unknown key used to be stored as-is: the API answered "updated" for a name nothing reads
            # (`vat_rate` for the real `tax_rate`), so the owner believed the setting was in force. Say the name
            # and the names that exist instead.
            errors[key] = f"unknown setting; allowed: {', '.join(sorted(VALIDATORS))}"
            continue
        try:
            clean[key] = check(value)
        except ValueError as e:
            errors[key] = str(e)
    return clean, errors


def audit_summary(old: dict[str, str], new: dict[str, str]) -> str:
    parts = []
    for k, v in new.items():
        if old.get(k) == v:
            continue
        if k in _HIDE:
            parts.append(f"{k}: changed")
        else:
            parts.append(f"{k}: {old.get(k, '(unset)')[:40]} -> {v[:40]}")
    return "; ".join(parts) or "no changes"
