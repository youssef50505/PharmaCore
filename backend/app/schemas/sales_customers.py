import re
from datetime import date, datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from decimal import Decimal
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required, _ascii_digits_id


class SaleItemIn(_Base):
    medicine_id: int
    quantity: int = Field(gt=0, le=100_000)
    discount_amount: Decimal = Field(default=Decimal("0"), ge=0, le=MAX_MONEY, allow_inf_nan=False)
    unit: str = "box"  # box, strip or tablet
    # the unit price the till showed the cashier when the line was scanned. The server still prices the
    # line itself; this is only compared against that price so a catalogue change between scan and F9
    # cannot silently bill a price the customer never agreed to (price_changed).
    unit_price: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)


class ControlledCaptureIn(_Base):
    """Prescription details for one controlled medicine on the invoice, keyed by medicine_id in SaleCreate."""
    prescription_no: str = Field(min_length=1, max_length=60)
    patient_name: str = Field(min_length=1, max_length=140)
    patient_national_id: str = Field(min_length=14, max_length=14, pattern=r"^[0-9]{14}$")
    prescriber_name: str = Field(min_length=1, max_length=140)
    prescriber_license: str = Field(default="", max_length=60)
    _trim = field_validator("prescription_no", "patient_name", "prescriber_name", mode="after")(_strip_required)
    _digits = field_validator("patient_national_id", mode="before")(_ascii_digits_id)


class PaymentIn(_Base):
    """One tender leg of a split payment, e.g. 60 cash + 40 card."""
    method: str
    amount: Decimal = Field(gt=0, le=MAX_MONEY, allow_inf_nan=False)


class SaleCreate(_Base):
    branch_id: int
    customer_id: Optional[int] = None
    items: List[SaleItemIn]
    discount_amount: Decimal = Field(default=Decimal("0"), ge=0, le=MAX_MONEY, allow_inf_nan=False)
    # left out is not the same as zero: a shop with a rate set refuses a sale that does not state its rate, and a
    # shop without one records the line with no rate at all (#2281)
    tax_rate: Optional[Decimal] = Field(default=None, ge=0, le=100)
    payment_method: str = "cash"
    amount_paid: Decimal = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    payments: Optional[List[PaymentIn]] = None  # split tender; when set it replaces payment_method/amount_paid
    # prescription capture for controlled medicines on this invoice, keyed by medicine_id; required for every controlled line
    controlled_dispensing: Optional[Dict[int, ControlledCaptureIn]] = None
    # bill part of the invoice to the customer's insurer/company; the customer pays the rest through payment_method/payments
    insurance_policy_id: Optional[int] = None
    redeem_loyalty_points: int = Field(default=0, ge=0)
    idempotency_key: Optional[str] = None
    notes: str = Field(default="", max_length=255)  # the column is 255 wide: longer text is refused, never a database error
    customer_name: str = ""
    customer_phone: str = ""
    customer_address: str = ""
    order_type: str = "pickup"
    collect_at_door: bool = False  # delivery order whose cash the driver collects at the door, not at the till
    driver_id: Optional[int] = None


class HeldDiscardIn(_Base):
    """Why a parked cart was thrown away. The reason is the audit line: it is required, not optional."""
    reason: str = Field(min_length=1, max_length=255)

    @field_validator("reason")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        v = (v or "").strip()
        if not v:
            raise ValueError("reason_required")
        return v


class CustomerCreate(_Base):
    # a family shares one line: the server answers "this number is on file for X" and the pharmacist decides,
    # sending this flag when they mean to add a second customer on it
    allow_shared_phone: bool = False
    name_en: str = Field(min_length=1, max_length=140)
    name_ar: str = Field(default="", max_length=140)
    phone: str = Field(min_length=4, max_length=40)
    email: str = Field(default="", max_length=120)
    address: str = Field(min_length=2, max_length=255)
    allergies: str = Field(default="", max_length=255)
    chronic_conditions: str = Field(default="", max_length=255)
    notes: str = ""
    next_refill_date: Optional[date] = None
    # a limit the caller sets when the card is opened, so a migration or an integration does not have to create the
    # customer and then set the limit in a second call (owner only, exactly like the update path, #1713)
    credit_limit: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)


class CustomerUpdate(_Base):
    allow_shared_phone: bool = False
    name_en: Optional[str] = Field(default=None, max_length=140)
    name_ar: Optional[str] = Field(default=None, max_length=140)
    phone: Optional[str] = Field(default=None, max_length=40)
    email: Optional[str] = Field(default=None, max_length=120)
    address: Optional[str] = Field(default=None, max_length=255)
    allergies: Optional[str] = Field(default=None, max_length=255)
    chronic_conditions: Optional[str] = Field(default=None, max_length=255)
    notes: Optional[str] = None
    debt_balance: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    credit_limit: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)  # null clears the limit (owner only)
    next_refill_date: Optional[date] = None


class ShiftOpen(_Base):
    branch_id: Optional[int] = None
    register_id: Optional[int] = None  # which drawer; a branch with one drawer can leave it out
    opening_cash: Decimal = Field(default=Decimal("0"), ge=0, le=MAX_MONEY, allow_inf_nan=False)
    member_ids: list[int] = Field(default_factory=list)


class RegisterIn(_Base):
    branch_id: Optional[int] = None
    name: str = Field(min_length=1, max_length=60)


class ShiftReopen(_Base):
    reason: str = Field(min_length=5, max_length=255)
    # the cash left in the drawer at the moment of reopening. No default on purpose: null is "not stated", and a
    # zero nobody counted would look on the page exactly like a zero somebody counted (#2028)
    counted_cash: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)


class ShiftClose(_Base):
    counted_cash: Decimal = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    notes: str = Field(default="", max_length=255)
    difference_reason: str = Field(default="", max_length=255)
    # an owner counting somebody else's drawer closed writes why; it is audited with the close
    close_reason: str = Field(default="", max_length=255)


class ShiftHandoverIn(_Base):
    to_user_id: int
    counted_cash: Decimal = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    difference_reason: str = Field(default="", max_length=255)
    notes: str = Field(default="", max_length=255)


class ReturnLine(_Base):
    sale_item_id: int
    quantity: int = Field(gt=0, le=100000)
    # the unit the customer is handing back; empty means the invoice line's own unit. A box line can come
    # back as strips or tablets, which is how a customer returns part of a box.
    unit: str = ""
    # what condition the goods came back in: sellable, damaged, expired or opened. Empty is refused by the service
    # (400 return_condition_required) rather than defaulted: a default of sellable is exactly the silent
    # "straight back on the shelf" this field exists to stop (#2014).
    condition: str = ""


class SaleReturnCreate(_Base):
    items: List[ReturnLine] = Field(min_length=1)
    reason: str = ""
    # optional: the money goes back the way the invoice was paid. A client that names a method the invoice cannot
    # honour is refused (return_method_not_honoured) rather than answered 200 with the method it asked for dropped.
    refund_method: Optional[str] = Field(default=None, max_length=40)
    idempotency_key: str = Field(default="", max_length=120)  # same key on a retry returns the first return, it never refunds twice


class ReturnInvoiceLine(_Base):
    medicine_id: int
    quantity: int = Field(gt=0, le=100000)
    unit: str = "box"  # box or tablet
    # sellable, damaged, expired or opened; empty is refused (400 return_condition_required) - see ReturnLine (#2014)
    condition: str = ""
    unit_price: Optional[Decimal] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)  # empty = current price
    batch_id: Optional[int] = None  # put it back in this batch
    batch_number: Optional[str] = Field(default=None, max_length=80)  # or open a new batch with these two (the column is 80 wide)
    expiry_date: Optional[date] = None
    # a name that matches no lot in this branch is refused, exactly like a batch_id that matches none (#2448). The
    # pharmacy that really takes back a lot it never stocked says so here, and only then is a lot opened: a typo in a
    # batch name must not become stock that no supplier delivered and no sale ever held.
    create_missing_batch: bool = False


class ReturnInvoiceCreate(_Base):
    branch_id: Optional[int] = None
    # the invoice the cashier is working on, when there is one: its lines are then the only source the return may
    # read, and the return is recorded against it instead of against whatever line the medicine was sold on last
    sale_id: Optional[int] = None
    # who is bringing the goods back. Optional, but a named customer's unpaid balance is settled before any cash
    # leaves the drawer: a credit customer must not be paid cash for goods they never paid for (#1711).
    customer_id: Optional[int] = None
    items: List[ReturnInvoiceLine] = Field(min_length=1)
    refund_method: str = "cash"
    reason: str = ""
    idempotency_key: str = Field(default="", max_length=120)


class RefundIn(_Base):
    """The body `POST /api/sales/{id}/refund` accepts: a reason, and nothing else.

    That route refunds the whole invoice; there is no partial body. It declared no body at all, so a caller sending
    `items` or `amount` - a partial refund - got 200 and a whole-invoice refund: "done" for something it never did
    (#2133). Any key this model does not declare is refused by name. `reason` stays accepted because real callers
    send it, and it now reaches the audit row instead of being dropped.
    """
    model_config = ConfigDict(extra="forbid")
    reason: Optional[str] = Field(default=None, max_length=500)
