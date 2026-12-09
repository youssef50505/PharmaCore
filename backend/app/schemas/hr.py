import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from decimal import Decimal
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


class AttendanceCorrection(_Base):
    """Owner/shift-manager fix of a recorded attendance row (e.g. a forgotten checkout). Audited."""
    check_in: Optional[datetime] = None
    check_out: Optional[datetime] = None


class PayrollBonusIn(_Base):
    user_id: int
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: Decimal = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)
