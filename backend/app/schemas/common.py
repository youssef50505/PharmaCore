import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator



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

    @model_validator(mode="before")
    @classmethod
    def _numbers_are_latin_digits(cls, data):
        """A number typed on an Arabic keyboard is read as the number it is.

        The counter is Arabic RTL, so ٥٠٠٠ in a salary box is a clerk typing, not a mistake. A numeric field's digits
        are translated to Latin before validation and everything else is left exactly as typed, so "٥٠٠٠" reads as
        5000 and "٥٠٠٠ ريال" is still refused because it is not a number. Text fields are untouched: a phone number
        keeps its Arabic-Indic digits, because it is a phone number and not a quantity.
        """
        if isinstance(data, dict):
            for name, info in cls.model_fields.items():
                value = data.get(name)
                if isinstance(value, str) and _is_number(info.annotation) and any(
                        ch.isdigit() and not ch.isascii() for ch in value):
                    data = {**data, name: value.translate(_ID_DIGITS)}
        return data


def _is_number(annotation) -> bool:
    """Whether a field's annotation is a number, so the digit rule applies to it and not to text."""
    return any(t in str(annotation) for t in ("Decimal", "float", "int"))


def _strip_required(cls, v):
    """Trim; a name made only of spaces is as empty as no name."""
    v = v.strip()
    if not v:
        raise ValueError("empty")
    return v


_ID_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def _ascii_digits_id(cls, v):
    """A national ID typed on an Arabic or Persian keyboard becomes ASCII digits (spaces around it go) before the
    14-digit check, so the register stores one form and a search by the ID finds it."""
    return v.translate(_ID_DIGITS).strip() if isinstance(v, str) else v


def _check_phone(cls, v):
    """Digits (Arabic-Indic or Latin), spaces, + - ( ) only, up to 40 characters; blank is fine."""
    if v is None or v.strip() == "":
        return "" if v is not None else v
    v = v.strip()
    if not re.fullmatch(r"[\d+\-\s()]{1,40}", v):
        raise ValueError("invalid phone")
    return v
