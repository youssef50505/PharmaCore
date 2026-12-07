import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


class SettingsUpdate(_Base):
    # a body that says `vat_rate` (a key nothing reads) must fail loudly instead of being ignored
    model_config = ConfigDict(extra="forbid")
    settings: dict[str, str | int | float]

    @field_validator("settings")
    @classmethod
    def _numbers_become_strings(cls, value: dict) -> dict[str, str]:
        """`14` means what `"14"` means. A rate, a count, a grace period - a number is the natural shape for every
        one of them, and refusing it while accepting the string taught the caller nothing except to send a string
        and wonder why. Booleans are not numbers here: `True` is an int in Python, and a flag is written "true".
        """
        out: dict[str, str] = {}
        for key, raw in value.items():
            if isinstance(raw, bool):
                out[key] = "true" if raw else "false"
            elif isinstance(raw, (int, float)):
                out[key] = str(raw)
            elif isinstance(raw, str):
                out[key] = raw
            else:
                raise ValueError(f"{key}: value must be a string or a number")
        return out
