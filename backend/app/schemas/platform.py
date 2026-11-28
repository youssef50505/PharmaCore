import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


class SettingsUpdate(_Base):
    settings: dict[str, str]
