"""Request bodies of the shift and delivery endpoints."""
from decimal import Decimal
from pydantic import BaseModel, Field


class ReceiptPrintIn(BaseModel):
    """One print of a sale's receipt, recorded so the pharmacy can say which paper is the original (#1700)."""
    copies: int = Field(default=1, ge=1, le=10)
    reprint: bool = False


class ShiftCashOut(BaseModel):
    """Money taken out of the drawer during the shift (e.g. an electricity bill)."""
    category: str = "utilities"
    description: str = Field(min_length=3, max_length=255)
    amount: Decimal = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    reference_no: str = Field(default="", max_length=80)


class ShiftCorrectionIn(BaseModel):
    """An owner's administrative correction on a closed shift: a signed cash amount and a written reason."""
    correction_type: str = "cash_adjustment"
    adjustment_amount: Decimal = Field(ge=-1_000_000, le=1_000_000, allow_inf_nan=False)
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
    collected_amount: Decimal | None = Field(default=None, ge=0, le=1_000_000, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)


class DeliveryRemitIn(BaseModel):
    """The driver hands over the cash he collected at the door; it enters the drawer that takes it."""
    amount: Decimal = Field(gt=0, le=1_000_000, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)


class InsuranceCompanyIn(BaseModel):
    name_en: str = Field(min_length=1, max_length=140)
    name_ar: str = Field(default="", max_length=140)
    kind: str = "insurer"  # insurer | company
    phone: str = Field(default="", max_length=40)
    contact_person: str = Field(default="", max_length=140)
    default_coverage_pct: float = Field(default=0.0, ge=0, le=100, allow_inf_nan=False)
    notes: str = Field(default="", max_length=2000)
    is_active: bool = True


class CustomerPolicyIn(BaseModel):
    company_id: int
    member_no: str = Field(default="", max_length=80)
    coverage_pct: float | None = Field(default=None, ge=0, le=100, allow_inf_nan=False)  # blank: the company default
    per_invoice_limit: float | None = Field(default=None, ge=0, le=1_000_000, allow_inf_nan=False)
    valid_from: str | None = None  # YYYY-MM-DD
    valid_to: str | None = None
    is_active: bool = True


class ClaimSettlementReverseIn(BaseModel):
    """Why a settlement is being taken back (#1981). Required: a reversal with no reason is a bookkeeping hole."""
    reason: str = Field(default="", max_length=255)


class ClaimSettlementIn(BaseModel):
    amount: Decimal = Field(gt=0, le=100_000_000, allow_inf_nan=False)
    method: str = Field(default="bank", max_length=40)
    reference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=255)
    # the drawer the cash was paid into (cash only). Blank: the money went to the safe and no drawer counts it.
    branch_id: int | None = None
    shift_id: int | None = None
