"""Request bodies for the shortage radar."""
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class ShortageCreate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    item_name: str = Field(default="", max_length=160)
    medicine_id: Optional[int] = None
    branch_id: Optional[int] = None
    customer_name: str = Field(default="", max_length=140)
    customer_phone: str = Field(default="", max_length=40)
    requested_qty: int = Field(default=1, ge=1, le=100_000)
    notes: str = Field(default="", max_length=255)


class ShortageUpdate(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    status: Optional[str] = None
    notes: Optional[str] = Field(default=None, max_length=255)
    requested_qty: Optional[int] = Field(default=None, ge=1, le=100_000)
    customer_name: Optional[str] = Field(default=None, max_length=140)
    customer_phone: Optional[str] = Field(default=None, max_length=40)
