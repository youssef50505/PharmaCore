import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator



WEEKDAY_NAMES = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}


def _clean_weekly_off(v: Optional[str]) -> Optional[str]:
    """Normalize a weekly day off value: comma-separated English day names, default Friday."""
    if v is None:
        return None
    parts = [p.strip().title() for p in str(v).split(",") if p.strip()]
    bad = [p for p in parts if p.lower() not in WEEKDAY_NAMES]
    if bad:
        raise ValueError(f"Unknown day name(s): {', '.join(bad)}")
    return ",".join(parts) if parts else "Friday"


MAX_MONEY = 100_000_000


class _Base(BaseModel):
    """Every request model refuses NaN and Infinity: JSON `Infinity` passes a plain `ge=0` check and then
    breaks Decimal money maths (500) or lands in a money column."""
    model_config = ConfigDict(allow_inf_nan=False)


def _strip_required(cls, v):
    """Trim; a name made only of spaces is as empty as no name."""
    v = v.strip()
    if not v:
        raise ValueError("empty")
    return v


_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _clean_national_id(cls, v):
    """Arabic-Indic digits (Arabic keyboard) become Latin digits; exactly 14 digits remain, so the register stores one form."""
    v = v.strip().translate(_ARABIC_DIGITS)
    if not re.fullmatch(r"[0-9]{14}", v):
        raise ValueError("national id must be 14 digits")
    return v


def _check_phone(cls, v):
    """Digits (Arabic-Indic or Latin), spaces, + - ( ) only, up to 40 characters; blank is fine."""
    if v is None or v.strip() == "":
        return "" if v is not None else v
    v = v.strip()
    if not re.fullmatch(r"[\d+\-\s()]{1,40}", v):
        raise ValueError("invalid phone")
    return v
