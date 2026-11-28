"""Request bodies for attendance_report."""
from pydantic import BaseModel, Field


class PayrollLockIn(BaseModel):
    month: str = Field(pattern=r"^\d{4}-\d{2}$")
    note: str = Field(default="", max_length=255)
