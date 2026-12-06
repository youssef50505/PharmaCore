"""Validation for system settings. A bad value here can break sales (wallet fee) or hide alerts, so
every known key is checked before anything is saved. Unknown keys stay allowed (other pages store their
own flags) with one exception: a key one keystroke away from a real setting is refused. That is the typo
case, and it used to answer 200, store a new row the settings page then shows as a real setting, and leave
the key the owner meant to change untouched - so `tax_rat` looked saved while the tax rate never moved."""
from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from typing import Callable, Optional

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


def _brackets(v: str) -> str:
    """Monthly income-tax brackets as JSON: [{"up_to": number|null, "pct": 0-100}], ascending, last open-ended."""
    v = v.strip()
    if not v:
        return "[]"
    try:
        rows = json.loads(v)
    except ValueError:
        raise ValueError("must be a JSON list of tax brackets")
    if not isinstance(rows, list) or len(rows) > 20:
        raise ValueError("must be a JSON list of up to 20 brackets")
    out = []
    last = Decimal("0")
    for i, r in enumerate(rows):
        if not isinstance(r, dict):
            raise ValueError("each bracket must be an object")
        try:
            pct = Decimal(str(r.get("pct")))
        except InvalidOperation:
            raise ValueError("bracket pct must be a number")
        if not pct.is_finite() or not Decimal("0") <= pct <= Decimal("100"):
            raise ValueError("bracket pct must be between 0 and 100")
        up_to = r.get("up_to")
        if up_to is None:
            if i != len(rows) - 1:
                raise ValueError("only the last bracket can be open-ended (up_to null)")
            upper = None
        else:
            try:
                upper = Decimal(str(up_to))
            except InvalidOperation:
                raise ValueError("bracket up_to must be a number or null")
            if not upper.is_finite() or not Decimal("0") < upper <= Decimal("100000000"):
                raise ValueError("bracket up_to must be between 0 and 100000000")
            if upper <= last:
                raise ValueError("brackets must ascend")
            last = upper
        out.append({"up_to": (format(upper.normalize(), "f") if upper is not None else None), "pct": format(pct.normalize(), "f")})
    if out and out[-1]["up_to"] is not None:
        raise ValueError("the last bracket must be open-ended (up_to null)")
    return json.dumps(out, separators=(",", ":"))

VALIDATORS: dict[str, Callable[[str], str]] = {
    "pharmacy_name_en": _text(120, required=True),
    "pharmacy_name_ar": _text(120, required=True),
    "phone": _text(30),
    "tax_number": _text(40),
    "receipt_footer_en": _text(300),
    "receipt_footer_ar": _text(300),
    "near_expiry_days": _int(1, 365),
    "po_approval_limit": _decimal(Decimal("0"), Decimal("100000000")),  # 0 = no approval step
    "stocktake_approval_value": _decimal(Decimal("0"), Decimal("100000000")),  # EGP at cost, 0 = no value limit
    "stocktake_approval_pct": _decimal(Decimal("0"), Decimal("100")),  # % of the counted stock value, 0 = no percent limit
    "default_min_stock": _int(0, 100000),
    "auto_logout_minutes": _int(5, 1440),
    "pricing_policy": _choice("default_price", "batch_price"),
    "default_language": _choice("en", "ar"),
    "currency": _text(5, required=True),
    "currency_symbol_ar": _text(10, required=True),
    "wallet_fee_pct": _decimal(Decimal("0"), Decimal("100")),
    "tax_rate": _decimal(Decimal("0"), Decimal("100")),
    "working_hours": _text(60),
    "shift_difference_threshold": _decimal(Decimal("0"), Decimal("1000000")),
    "assistant_can_purchase": _choice("true", "false"),
    "cash_out_approval_threshold": _decimal(Decimal("0"), Decimal("1000000")),
    "held_invoice_ttl_hours": _int(1, 168),  # how long a cart parked at the till waits before it drops off the list
    "alert_low_stock": _flag,
    "alert_expiry": _flag,
    "alert_payables": _flag,
    "alert_shift_difference": _flag,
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

# Keys the app stores that carry no validator of their own: the receipt logo (a data URL, bounded by
# MAX_VALUE_LEN) and one alert-mute list per user, written by the alerts module.
KNOWN_UNVALIDATED = frozenset(_HIDE)
MUTE_KEY_PREFIX = "alert_mute_user_"
_OWNER_KEYS: Optional[frozenset[str]] = None


def owner_keys() -> frozenset[str]:
    """The keys other modules write with no validator here, taken from the modules that own them.

    The attendance auto-checkout flags are the reason this exists: a hand list of "keys another page owns" left
    them out, so a real setting was refused as a typo and the auto-checkout tests got 422 where they expect 200.
    Reading the constants from the owner means a rename there cannot leave this set stale. The import is late so
    this module stays cheap to import (attendance_service pulls in the schemas)."""
    global _OWNER_KEYS
    if _OWNER_KEYS is None:
        from app.modules.hr.attendance_service import AUTO_CHECKOUT_GRACE_KEY, AUTO_CHECKOUT_KEY

        _OWNER_KEYS = frozenset({AUTO_CHECKOUT_KEY, AUTO_CHECKOUT_GRACE_KEY})
    return _OWNER_KEYS


def is_known_setting(key: str) -> bool:
    """A key the app has a place for: one with a validator, one another page owns, or a per-user mute list."""
    return (
        key in VALIDATORS
        or key in KNOWN_UNVALIDATED
        or key.startswith(MUTE_KEY_PREFIX)
        or key in owner_keys()
    )


def one_edit_apart(a: str, b: str) -> bool:
    """True when a single insertion, deletion or substitution turns `a` into `b`."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y) == 1
    short, long = (a, b) if len(a) < len(b) else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


def typo_of(key: str) -> Optional[str]:
    """The real setting `key` is one keystroke away from, or None.

    Only one edit is a typo: `tax_rat` for `tax_rate`. A page that invents a genuinely new flag
    (`brand_new_flag`) is two or more edits from every setting and stays allowed, which is the contract the
    rest of the app relies on."""
    for known in sorted(VALIDATORS):
        if one_edit_apart(key, known):
            return known
    return None


def validate_settings(incoming: dict[str, str], stored_keys: Optional[set[str]] = None) -> tuple[dict[str, str], dict[str, str]]:
    """Returns (clean values, errors by key).

    `stored_keys` are the keys already in the database: a key that is stored stays writable even if this
    module does not know it, so a flag some page created earlier never becomes unsavable."""
    clean: dict[str, str] = {}
    errors: dict[str, str] = {}
    if len(incoming) > MAX_KEYS:
        return {}, {"_": f"too many settings in one request (max {MAX_KEYS})"}
    known = stored_keys or set()
    for key, raw in incoming.items():
        value = "" if raw is None else str(raw)
        if not _KEY.match(key):
            errors[key] = "invalid setting name"
            continue
        if not is_known_setting(key) and key not in known:
            near = typo_of(key)
            if near is not None:
                # A typo must not answer 200: the owner would believe the setting he meant had been saved.
                errors[key] = f"unknown setting name; did you mean {near}?"
                continue
        if len(value) > MAX_VALUE_LEN:
            errors[key] = "value is too large"
            continue
        check = VALIDATORS.get(key)
        if check is None:
            clean[key] = value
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
