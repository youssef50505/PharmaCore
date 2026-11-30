import re
from datetime import date, datetime
from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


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


class ExpenseCreate(_Base):
    branch_id: int
    category: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=255)
    amount: float = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)
    payment_method: str = Field(default="cash", max_length=40)
    shift_id: Optional[int] = None  # the drawer the cash came out of; left out, the open drawer of the branch is used
    expense_date: Optional[date] = None
    reference_no: str = Field(default="", max_length=80)

    _trim = field_validator("category", "description", mode="after")(_strip_required)


class SupplierPriceIn(_Base):
    medicine_id: int
    unit_price: float = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)
    lead_days: int = Field(default=0, ge=0, le=365)
    min_order_qty: int = Field(default=1, ge=1, le=1000000)


class SupplierPricesUpdate(_Base):
    prices: List[SupplierPriceIn] = Field(min_length=1, max_length=500)
