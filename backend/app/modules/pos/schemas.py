"""Request bodies of the shift and delivery endpoints."""
from pydantic import BaseModel, Field


class ShiftCashOut(BaseModel):
    """Money taken out of the drawer during the shift (e.g. an electricity bill)."""
    category: str = "utilities"
    description: str = Field(min_length=3, max_length=255)
    amount: float = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    reference_no: str = Field(default="", max_length=80)


class ShiftCorrectionIn(BaseModel):
    """An owner's administrative correction on a closed shift: a signed cash amount and a written reason."""
    correction_type: str = "cash_adjustment"
    adjustment_amount: float = Field(ge=-1_000_000, le=1_000_000, allow_inf_nan=False)
    reason: str = Field(min_length=3, max_length=255)


class CashOutDecision(BaseModel):
    note: str = Field(default="", max_length=255)


class CashOutReject(BaseModel):
    note: str = Field(min_length=3, max_length=255)


class DeliveryAssignIn(BaseModel):
    """Hand a delivery order to a driver (also used for reassignment after a failed run)."""
    driver_id: int
    note: str = Field(default="", max_length=255)


class DeliveryCompleteIn(BaseModel):
    """The driver is back with a result: delivered (with the cash collected) or failed (with a reason)."""
    collected_amount: float | None = Field(default=None, ge=0, le=1_000_000, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)
