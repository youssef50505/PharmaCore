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


_DIGIT_MAP = {**{0x0660 + i: 48 + i for i in range(10)}, **{0x06F0 + i: 48 + i for i in range(10)}, **{0xFF10 + i: 48 + i for i in range(10)}}


def _ascii_digits(cls, v):
    """Arabic-Indic, Persian and full-width digits become 0-9, so an ID typed on an Arabic keyboard is one value."""
    return v.translate(_DIGIT_MAP).strip() if isinstance(v, str) else v


class _PrescriptionBase(_Base):
    """Prescription details of a controlled medicine, shared by the till capture and the later record.
    Required texts are trimmed and may not be only spaces; the national ID is 14 ASCII digits."""
    prescription_no: str = Field(min_length=1, max_length=60)
    patient_name: str = Field(min_length=1, max_length=140)
    patient_national_id: str = Field(min_length=14, max_length=14, pattern=r"^[0-9]{14}$")
    prescriber_name: str = Field(min_length=1, max_length=140)
    prescriber_license: str = Field(default="", max_length=60)

    _digits = field_validator("patient_national_id", mode="before")(_ascii_digits)
    _trim = field_validator("prescription_no", "patient_name", "prescriber_name", mode="after")(_strip_required)

    @field_validator("prescriber_license", mode="after")
    @classmethod
    def _trim_license(cls, v):
        return v.strip()


def _check_phone(cls, v):
    """Digits (Arabic-Indic or Latin), spaces, + - ( ) only, up to 40 characters; blank is fine."""
    if v is None or v.strip() == "":
        return "" if v is not None else v
    v = v.strip()
    if not re.fullmatch(r"[\d+\-\s()]{1,40}", v):
        raise ValueError("invalid phone")
    return v
