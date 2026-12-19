"""Request bodies for customers and drivers."""
from typing import Optional

from decimal import Decimal
from pydantic import BaseModel, Field


class DriverIn(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None


class CustomerPaymentIn(BaseModel):
    """A customer paying down their credit debt at the counter."""
    amount: Decimal = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    method: str = "cash"  # cash | card | instapay | wallet
    branch_id: int
    note: str = Field(default="", max_length=255)
    idempotency_key: str | None = Field(default=None, max_length=120)


class CustomerWriteOffIn(BaseModel):
    """The owner giving up on part or all of a customer's debt. The reason is required: a written-off debt with no
    reason is a number nobody can defend a year later."""
    amount: Decimal = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    reason: str = Field(min_length=3, max_length=255)


class CustomerMergeIn(BaseModel):
    """Joining two cards of the same person. `snapshot` is the preview the admin read, and is required."""
    source_id: int
    target_id: int
    snapshot: str = Field(default="", max_length=128)
