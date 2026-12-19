import re
from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from decimal import Decimal
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


MAX_QUANTITY = 1_000_000  # units on one line; far above any real order and well inside a 32-bit column


class SupplierCreate(_Base):
    # lengths match the columns, so a long value is a clean 422 and not a database error
    name_en: str = Field(min_length=1, max_length=150)
    name_ar: str = Field(min_length=1, max_length=150)
    contact_person: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=120)
    address: str = Field(default="", max_length=255)
    tax_id: str = Field(default="", max_length=60)
    payment_terms: str = Field(default="Net 30", max_length=80)

    _trim = field_validator("name_en", "name_ar", mode="after")(_strip_required)
    _phone = field_validator("phone", mode="after")(_check_phone)


class SupplierUpdate(_Base):
    name_en: Optional[str] = Field(default=None, min_length=1, max_length=150)
    name_ar: Optional[str] = Field(default=None, min_length=1, max_length=150)
    contact_person: Optional[str] = Field(default=None, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=40)
    email: Optional[str] = Field(default=None, max_length=120)
    address: Optional[str] = Field(default=None, max_length=255)
    tax_id: Optional[str] = Field(default=None, max_length=60)
    payment_terms: Optional[str] = Field(default=None, max_length=80)

    @field_validator("*", mode="before")
    @classmethod
    def _no_null(cls, v):
        # every supplier column is NOT NULL or reads back as text: an explicit null is a 422, not a 409/NULL row
        if v is None:
            raise ValueError("null is not allowed; leave the field out to keep it")
        return v

    @field_validator("name_en", "name_ar", mode="after")
    @classmethod
    def _trim_names(cls, v):
        return None if v is None else _strip_required(cls, v)

    _phone = field_validator("phone", mode="after")(_check_phone)


class PurchaseOrderItemIn(_Base):
    medicine_id: int
    quantity_ordered: int = Field(gt=0, le=MAX_QUANTITY)
    unit_cost: Decimal = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    # the unit the quantity is ordered in; a purchase order is a box order (receiving books a batch in boxes)
    unit: str = Field(default="box", max_length=10)


class PurchaseOrderCreate(_Base):
    supplier_id: int
    branch_id: int
    expected_date: Optional[date] = None
    notes: str = Field(default="", max_length=2000)
    tax_amount: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)  # input VAT from the supplier invoice; unit costs are net of it
    items: List[PurchaseOrderItemIn] = Field(max_length=500)


class ReceivePOItemIn(_Base):
    item_id: int
    quantity_received: int = Field(gt=0, le=MAX_QUANTITY)
    batch_number: str = Field(min_length=1, max_length=80)
    manufacture_date: Optional[date] = None
    expiry_date: date
    batch_selling_price: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    update_default_selling_price: bool = False
    new_default_selling_price: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    # the same explicit switch the medicine form carries: past the shop's limit only the owner can say yes, and a
    # receipt is no more a way around that than an edit is (#1969)
    approve_price_change: bool = False


class ReceivePORequest(_Base):
    items: List[ReceivePOItemIn]


class SupplierReturnIn(_Base):
    batch_id: int
    quantity: int = Field(gt=0, le=MAX_QUANTITY)
    # boxes by default, so every existing caller keeps its meaning; tablets for a lot left as an opened box
    unit: Literal["box", "tablet"] = "box"
    reason: str = Field(min_length=1, max_length=255)

    _trim = field_validator("reason", mode="after")(_strip_required)  # spaces only is as empty as no reason


class SupplierPaymentIn(_Base):
    supplier_id: int
    purchase_order_id: Optional[int] = None
    # A sub-piastre amount is refused at the page, where the person is told "two decimals at most", and rounded
    # half-up here by design (decided 2026-12-06, see tests/test_finance_page_api.py): the human never gets a
    # silent round, and the API keeps the documented edge a script or an integration already relies on.
    amount: Decimal = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)
    # lengths match the SupplierPayment columns, so a long value is a clean 422 and not a database error
    payment_method: str = Field(default="bank_transfer", max_length=40)
    reference_no: str = Field(default="", max_length=80)
    notes: str = Field(default="", max_length=255)
    branch_id: Optional[int] = None  # which branch's drawer a cash payment comes out of; default: the payer's branch

    @field_validator("payment_method", mode="after")
    @classmethod
    def _normalize_method(cls, v):
        # "CASH" or " cash " must still be cash: the drawer and the ledger compare against the exact lowercase value
        return v.strip().lower() or "bank_transfer"


class ExpenseCreate(_Base):
    branch_id: int
    category: str = Field(min_length=1, max_length=60)
    description: str = Field(min_length=1, max_length=255)
    amount: Decimal = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)
    payment_method: str = Field(default="cash", max_length=40)
    shift_id: Optional[int] = None  # the drawer the cash came out of; left out, the open drawer of the branch is used
    expense_date: Optional[date] = None
    reference_no: str = Field(default="", max_length=80)

    _trim = field_validator("category", "description", mode="after")(_strip_required)


class SupplierPriceIn(_Base):
    medicine_id: int
    unit_price: Decimal = Field(ge=0.005, le=MAX_MONEY, allow_inf_nan=False)  # below half a piastre it would store as 0.00, the "cheapest" quote
    lead_days: int = Field(default=0, ge=0, le=365)
    min_order_qty: int = Field(default=1, ge=1, le=1000000)


class SupplierPricesUpdate(_Base):
    prices: List[SupplierPriceIn] = Field(min_length=1, max_length=500)
