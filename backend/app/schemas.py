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


class LoginRequest(_Base):
    username: str = Field(min_length=1, max_length=60)
    password: str = Field(min_length=1, max_length=128)


class ChangePasswordRequest(_Base):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class MedicineCreate(_Base):
    name_en: str = Field(min_length=1)
    name_ar: str = Field(min_length=1)
    brand_name: str = ""
    active_ingredient: str = ""
    barcode: str = Field(min_length=1)
    category: str = "General"
    manufacturer: str = ""
    dosage_form: str = "Tablet"
    strength: str = ""
    package_size: str = ""
    purchase_price: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    selling_price: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    min_stock: int = Field(default=15, ge=0)
    storage_requirements: str = "Room temp (<25°C)"
    image_url: str = ""
    requires_prescription: bool = False
    strips_per_box: int = Field(default=1, ge=1, le=100)
    tablets_per_strip: int = Field(default=1, ge=1, le=1000)
    initial_quantity: int = Field(default=0, ge=0)
    batch_number: Optional[str] = None
    manufacture_date: Optional[date] = None
    expiry_date: Optional[date] = None
    branch_id: Optional[int] = None

    _trim = field_validator("name_en", "name_ar", "barcode", mode="after")(_strip_required)


class MedicineUpdate(_Base):
    name_en: Optional[str] = None
    name_ar: Optional[str] = None
    brand_name: Optional[str] = None
    active_ingredient: Optional[str] = None
    barcode: Optional[str] = None
    category: Optional[str] = None
    manufacturer: Optional[str] = None
    dosage_form: Optional[str] = None
    strength: Optional[str] = None
    package_size: Optional[str] = None
    purchase_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    selling_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    min_stock: Optional[int] = Field(default=None, ge=0)
    storage_requirements: Optional[str] = None
    image_url: Optional[str] = None
    requires_prescription: Optional[bool] = None
    strips_per_box: Optional[int] = Field(default=None, ge=1, le=100)
    tablets_per_strip: Optional[int] = Field(default=None, ge=1, le=1000)
    is_active: Optional[bool] = None

    @field_validator("name_en", "name_ar", "barcode", mode="after")
    @classmethod
    def _trim_present(cls, v):
        return _strip_required(cls, v) if v is not None else v


class BatchCreate(_Base):
    medicine_id: int
    branch_id: int
    supplier_id: Optional[int] = None
    batch_number: str = Field(min_length=1)
    manufacture_date: Optional[date] = None
    expiry_date: date
    quantity: int = Field(gt=0)
    purchase_price: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    selling_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)

    _trim = field_validator("batch_number", mode="after")(_strip_required)


class SaleItemIn(_Base):
    medicine_id: int
    quantity: int = Field(gt=0, le=100_000)
    discount_amount: float = Field(default=0.0, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    unit: str = "box"  # box, strip or tablet


class SaleCreate(_Base):
    branch_id: int
    customer_id: Optional[int] = None
    items: List[SaleItemIn]
    discount_amount: float = Field(default=0.0, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    tax_rate: float = Field(default=0.0, ge=0, le=100)
    payment_method: str = "cash"
    amount_paid: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    redeem_loyalty_points: int = Field(default=0, ge=0)
    idempotency_key: Optional[str] = None
    notes: str = ""
    customer_name: str = ""
    customer_phone: str = ""
    customer_address: str = ""
    order_type: str = "pickup"
    driver_id: Optional[int] = None


class StockAdjustmentIn(_Base):
    medicine_id: int
    batch_id: Optional[int] = None
    branch_id: int
    movement_type: str
    quantity: int = Field(gt=0)
    reason: str = ""


class StocktakeItemIn(_Base):
    batch_id: int
    physical_quantity: int = Field(ge=0)
    reason: str = "Physical stocktake count"


class SupplierCreate(_Base):
    name_en: str = Field(min_length=1)
    name_ar: str = Field(min_length=1)
    contact_person: str = ""
    phone: str = ""
    email: str = ""
    address: str = ""
    tax_id: str = ""
    payment_terms: str = "Net 30"


class SupplierUpdate(_Base):
    name_en: Optional[str] = Field(default=None, min_length=1)
    name_ar: Optional[str] = Field(default=None, min_length=1)
    contact_person: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    tax_id: Optional[str] = None
    payment_terms: Optional[str] = None


class PurchaseOrderItemIn(_Base):
    medicine_id: int
    quantity_ordered: int = Field(gt=0)
    unit_cost: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)


class PurchaseOrderCreate(_Base):
    supplier_id: int
    branch_id: int
    expected_date: Optional[date] = None
    notes: str = ""
    items: List[PurchaseOrderItemIn]


class ReceivePOItemIn(_Base):
    item_id: int
    quantity_received: int = Field(gt=0)
    batch_number: str = Field(min_length=1)
    manufacture_date: Optional[date] = None
    expiry_date: date
    batch_selling_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    update_default_selling_price: bool = False
    new_default_selling_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)


class ReceivePORequest(_Base):
    items: List[ReceivePOItemIn]


class SupplierReturnIn(_Base):
    batch_id: int
    quantity: int = Field(gt=0)
    reason: str = Field(min_length=1)


class SupplierPaymentIn(_Base):
    supplier_id: int
    purchase_order_id: Optional[int] = None
    amount: float = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)
    payment_method: str = "bank_transfer"
    reference_no: str = ""
    notes: str = ""
    branch_id: Optional[int] = None  # which branch's drawer a cash payment comes out of; default: the payer's branch


class CustomerCreate(_Base):
    name_en: str = Field(min_length=1)
    name_ar: str = ""
    phone: str = Field(min_length=4)
    email: str = ""
    address: str = Field(min_length=2)
    allergies: str = ""
    chronic_conditions: str = ""
    notes: str = ""
    next_refill_date: Optional[date] = None


class CustomerUpdate(_Base):
    name_en: Optional[str] = None
    name_ar: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    allergies: Optional[str] = None
    chronic_conditions: Optional[str] = None
    notes: Optional[str] = None
    debt_balance: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    next_refill_date: Optional[date] = None


class ExpenseCreate(_Base):
    branch_id: int
    category: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=255)
    amount: float = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)
    payment_method: str = Field(default="cash", max_length=40)
    expense_date: Optional[date] = None
    reference_no: str = Field(default="", max_length=80)

    _trim = field_validator("category", "description", mode="after")(_strip_required)


class AttendanceCorrection(_Base):
    """Owner/shift-manager fix of a recorded attendance row (e.g. a forgotten checkout). Audited."""
    check_in: Optional[datetime] = None
    check_out: Optional[datetime] = None


class UserCreate(_Base):
    username: str = Field(min_length=3, max_length=60, pattern=r"^[\w.@-]+$")
    password: str = Field(min_length=8, max_length=128)
    full_name_en: str = Field(min_length=1, max_length=120)
    full_name_ar: str = Field(min_length=1, max_length=120)
    email: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=40)
    role: str = Field(default="pharmacist", max_length=30)
    branch_id: Optional[int] = None
    salary: float = Field(default=0.0, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    shift_schedule: str = Field(default="Morning (09:00 - 17:00)", max_length=120)
    weekly_off: str = Field(default="Friday", max_length=120)

    _trim = field_validator("full_name_en", "full_name_ar", mode="after")(_strip_required)

    @field_validator("weekly_off")
    @classmethod
    def _v_off(cls, v):
        return _clean_weekly_off(v)


CONTRACT_TYPES = ("", "permanent", "fixed_term", "probation", "part_time")


class UserUpdate(_Base):
    full_name_en: Optional[str] = Field(default=None, max_length=120)
    full_name_ar: Optional[str] = Field(default=None, max_length=120)
    email: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=40)
    role: Optional[str] = Field(default=None, max_length=30)
    branch_id: Optional[int] = None
    salary: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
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


class PayrollBonusIn(_Base):
    user_id: int
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    amount: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    note: str = Field(default="", max_length=255)


class PermissionOverridesUpdate(_Base):
    """Per-employee permission keys granted (allow) or taken away (deny) on top of the role."""
    allow: List[str] = []
    deny: List[str] = []


def _check_phone(cls, v):
    """Digits (Arabic-Indic or Latin), spaces, + - ( ) only, up to 40 characters; blank is fine."""
    if v is None or v.strip() == "":
        return "" if v is not None else v
    v = v.strip()
    if not re.fullmatch(r"[\d+\-\s()]{1,40}", v):
        raise ValueError("invalid phone")
    return v


class BranchCreate(_Base):
    name_en: str = Field(min_length=1, max_length=120)
    name_ar: str = Field(min_length=1, max_length=120)
    code: str = Field(min_length=2, max_length=30, pattern=r"^[\w.-]+$")
    address: str = Field(default="", max_length=255)
    phone: str = Field(default="", max_length=40)
    manager_name: str = Field(default="", max_length=120)

    _trim = field_validator("name_en", "name_ar", mode="after")(_strip_required)
    _phone = field_validator("phone", mode="after")(_check_phone)


class BranchUpdate(_Base):
    name_en: Optional[str] = Field(default=None, min_length=1, max_length=120)
    name_ar: Optional[str] = Field(default=None, min_length=1, max_length=120)
    code: Optional[str] = Field(default=None, min_length=2, max_length=30, pattern=r"^[\w.-]+$")
    address: Optional[str] = Field(default=None, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=40)
    manager_name: Optional[str] = Field(default=None, max_length=120)
    is_active: Optional[bool] = None

    _phone = field_validator("phone", mode="after")(_check_phone)


class StockTransferCreate(_Base):
    from_branch_id: int
    to_branch_id: int
    medicine_id: int
    quantity: int = Field(gt=0)
    notes: str = ""


class SettingsUpdate(_Base):
    settings: dict[str, str]



class ShiftOpen(_Base):
    branch_id: Optional[int] = None
    opening_cash: float = Field(default=0.0, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    member_ids: list[int] = Field(default_factory=list)


class ShiftReopen(_Base):
    reason: str = Field(min_length=5, max_length=255)


class ShiftClose(_Base):
    counted_cash: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    notes: str = Field(default="", max_length=255)
    difference_reason: str = Field(default="", max_length=255)


class ShiftHandoverIn(_Base):
    to_user_id: int
    counted_cash: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    difference_reason: str = Field(default="", max_length=255)
    notes: str = Field(default="", max_length=255)


class ReturnLine(_Base):
    sale_item_id: int
    quantity: int = Field(gt=0, le=100000)


class SaleReturnCreate(_Base):
    items: List[ReturnLine] = Field(min_length=1)
    reason: str = ""


class ReturnInvoiceLine(_Base):
    medicine_id: int
    quantity: int = Field(gt=0, le=100000)
    unit: str = "box"  # box or tablet
    unit_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)  # empty = current price
    batch_id: Optional[int] = None  # put it back in this batch
    batch_number: Optional[str] = None  # or open a new batch with these two
    expiry_date: Optional[date] = None


class ReturnInvoiceCreate(_Base):
    branch_id: Optional[int] = None
    items: List[ReturnInvoiceLine] = Field(min_length=1)
    refund_method: str = "cash"
    reason: str = ""
