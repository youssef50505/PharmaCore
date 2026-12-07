import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


def _strip_text(cls, v):
    return v.strip() if isinstance(v, str) else v


class LoginRequest(_Base):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(_Base):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class UserCreate(_Base):
    # ASCII only: Python's \w matches Unicode letters, so a Cyrillic lookalike username
    # ("аdmin") passed both the pattern and the case-insensitive uniqueness check, giving
    # two visually identical names in the roster and the audit trail (D73). The setup
    # wizard has always enforced ASCII; this path now matches it.
    username: str = Field(min_length=3, max_length=60, pattern=r"^[A-Za-z0-9_.@-]+$")
    password: str = Field(min_length=8, max_length=128)
    full_name_en: str = Field(min_length=1, max_length=120)
    full_name_ar: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=40)
    # the least a selling account needs: a default of "pharmacist" handed out profit and stock powers to anyone created
    # in a hurry (issue 1868)
    role: str = Field(default="assistant", max_length=30)
    branch_id: Optional[int] = None
    # no default: a salary is a figure someone writes, and None means "nobody wrote one" so the service can refuse it
    # for a staff account instead of quietly paying 0 (issue 1868)
    salary: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    insured_salary: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    insurance_employer_pct: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    allowance: float = Field(default=0.0, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    shift_schedule: str = Field(default="Morning (09:00 - 17:00)", max_length=120)
    weekly_off: str = Field(default="Friday", max_length=120)

    _trim = field_validator("full_name_en", "full_name_ar", mode="after")(_strip_required)
    _phone = field_validator("phone", mode="after")(_check_phone)
    _email = field_validator("email", mode="after")(_strip_text)

    @field_validator("weekly_off")
    @classmethod
    def _v_off(cls, v):
        return _clean_weekly_off(v)


CONTRACT_TYPES = ("", "permanent", "fixed_term", "probation", "part_time")


_USER_NOT_NULLABLE = ("full_name_en", "full_name_ar", "email", "phone", "role", "salary", "shift_schedule", "weekly_off",
                      "is_active", "contract_type", "contract_notes", "password")


class UserUpdate(_Base):
    full_name_en: Optional[str] = Field(default=None, max_length=120)
    full_name_ar: Optional[str] = Field(default=None, max_length=120)
    email: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=40)
    role: Optional[str] = Field(default=None, max_length=30)
    branch_id: Optional[int] = None
    salary: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    insured_salary: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    insurance_employer_pct: Optional[float] = Field(default=None, ge=0, le=100, allow_inf_nan=False)
    allowance: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    shift_schedule: Optional[str] = Field(default=None, max_length=120)
    weekly_off: Optional[str] = Field(default=None, max_length=120)
    overtime_limit_hours: Optional[float] = Field(default=None, ge=0, le=744, allow_inf_nan=False)
    overtime_multiplier: Optional[float] = Field(default=None, ge=0, le=10, allow_inf_nan=False)
    is_active: Optional[bool] = None
    hire_date: Optional[date] = None
    termination_date: Optional[date] = None
    contract_type: Optional[str] = Field(default=None, max_length=30)
    contract_end_date: Optional[date] = None
    contract_notes: Optional[str] = Field(default=None, max_length=500)
    salary_reason: Optional[str] = Field(default=None, max_length=255)

    @field_validator("full_name_en", "full_name_ar", mode="after")
    @classmethod
    def _v_names(cls, v):
        return _strip_required(cls, v) if v is not None else v

    _phone = field_validator("phone", mode="after")(_check_phone)
    _email = field_validator("email", mode="after")(_strip_text)

    @model_validator(mode="before")
    @classmethod
    def _no_null_on_required(cls, data):
        """An explicit null would be stored into a column that cannot be empty. Only these may be cleared with null."""
        if isinstance(data, dict):
            bad = [k for k, v in data.items() if v is None and k in _USER_NOT_NULLABLE]
            if bad:
                raise ValueError(f"{', '.join(sorted(bad))} cannot be null")
        return data

    @field_validator("contract_type")
    @classmethod
    def _v_ctype(cls, v):
        if v is not None and v not in CONTRACT_TYPES:
            raise ValueError("Unknown contract type.")
        return v

    @field_validator("weekly_off")
    @classmethod
    def _v_off(cls, v):
        return _clean_weekly_off(v)
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)


class PermissionOverridesUpdate(_Base):
    """Per-employee permission keys granted (allow) or taken away (deny) on top of the role."""
    allow: List[str] = []
    deny: List[str] = []
