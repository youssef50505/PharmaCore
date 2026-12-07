import re
from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required, _ascii_digits_id


_BARCODE_OK = re.compile(r"[\x21-\x7e]+")


def _barcode_printable_ascii(v):
    """A barcode is what a scanner sends: visible ASCII only. Zero-width characters, inner spaces, fullwidth or
    other non-ASCII symbols saved a code no scanner can type, so the medicine was unfindable and its twin with the
    real digits passed the unique index. Arabic-Indic digits are fine (the service stores them as ASCII)."""
    from app.shared.search import normalize_digits
    if v and not _BARCODE_OK.fullmatch(normalize_digits(v)):
        raise ValueError("barcode must be visible ASCII characters without spaces")
    return v


def _strip_required_visible(cls, v):
    """Trim like _strip_required, after removing the zero-width and direction characters pasted Arabic text
    carries: a name made only of those used to pass validation and be stripped to an empty string by the
    service, saving a medicine with a blank name."""
    from app.shared.search import strip_invisible
    v = strip_invisible(v).strip()
    if not v:
        raise ValueError("empty")
    return v


MAX_UNITS = 100_000_000  # units on one stock line; inside a 32-bit column, above the load test stock (10M)


class MedicineCreate(_Base):
    name_en: str = Field(min_length=1, max_length=160)
    name_ar: str = Field(min_length=1, max_length=160)
    brand_name: str = Field(default="", max_length=120)
    active_ingredient: str = Field(default="", max_length=180)
    # The barcode is optional (#1737). A pack with no manufacturer barcode used to be given a made-up number by the
    # form, which then reached the shelf: the scanner looked for the number on the box and never found the medicine.
    # Empty means "no barcode on the pack" and the service generates an in-store one, marked as generated.
    barcode: str = Field(default="", max_length=80)
    category: str = Field(default="General", max_length=80)
    manufacturer: str = Field(default="", max_length=120)
    dosage_form: str = Field(default="Tablet", max_length=60)
    strength: str = Field(default="", max_length=60)
    package_size: str = Field(default="", max_length=80)
    purchase_price: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    selling_price: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    min_stock: int = Field(default=15, ge=0, le=MAX_UNITS)
    storage_requirements: str = Field(default="Room temp (<25°C)", max_length=160)
    image_url: str = Field(default="", max_length=255)
    requires_prescription: bool = False
    controlled_class: Literal['', 'narcotic', 'psychotropic'] = ''
    strips_per_box: int = Field(default=1, ge=1, le=100)
    tablets_per_strip: int = Field(default=1, ge=1, le=1000)
    # The ETA item code the owner registers with the tax authority. The screen was sending it and this schema was
    # dropping it, so the column stayed empty and every receipt built from the row fell back to the barcode or was
    # refused outright (#1846).
    egs_tax_code: str = Field(default="", max_length=60)
    initial_quantity: int = Field(default=0, ge=0, le=MAX_UNITS)
    batch_number: Optional[str] = Field(default=None, max_length=80)
    manufacture_date: Optional[date] = None
    expiry_date: Optional[date] = None
    branch_id: Optional[int] = None

    _trim_names = field_validator("name_en", "name_ar", mode="after")(_strip_required_visible)
    @field_validator("barcode", mode="after")
    @classmethod
    def _barcode_optional(cls, v):
        """Surrounding whitespace is not part of the code, and an empty code means the pack has none (#1737). The
        charset check runs on what is left, so a pasted invisible character inside the code is still a refusal the
        person has to see, not something stripped quietly into a made-up in-store number."""
        return _barcode_printable_ascii(v.strip())


class MedicineUpdate(_Base):
    name_en: Optional[str] = Field(default=None, max_length=160)
    name_ar: Optional[str] = Field(default=None, max_length=160)
    brand_name: Optional[str] = Field(default=None, max_length=120)
    active_ingredient: Optional[str] = Field(default=None, max_length=180)
    barcode: Optional[str] = Field(default=None, max_length=80)
    category: Optional[str] = Field(default=None, max_length=80)
    manufacturer: Optional[str] = Field(default=None, max_length=120)
    dosage_form: Optional[str] = Field(default=None, max_length=60)
    strength: Optional[str] = Field(default=None, max_length=60)
    package_size: Optional[str] = Field(default=None, max_length=80)
    purchase_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    selling_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)
    min_stock: Optional[int] = Field(default=None, ge=0, le=MAX_UNITS)
    storage_requirements: Optional[str] = Field(default=None, max_length=160)
    image_url: Optional[str] = Field(default=None, max_length=255)
    requires_prescription: Optional[bool] = None
    controlled_class: Optional[Literal['', 'narcotic', 'psychotropic']] = None
    strips_per_box: Optional[int] = Field(default=None, ge=1, le=100)
    tablets_per_strip: Optional[int] = Field(default=None, ge=1, le=1000)
    egs_tax_code: Optional[str] = Field(default=None, max_length=60)
    is_active: Optional[bool] = None

    @field_validator("name_en", "name_ar", mode="after")
    @classmethod
    def _trim_present(cls, v):
        return _strip_required_visible(cls, v) if v is not None else v

    @field_validator("barcode", mode="after")
    @classmethod
    def _trim_barcode_present(cls, v):
        return _strip_required(cls, v) if v is not None else v

    _barcode_ascii = field_validator("barcode", mode="after")(_barcode_printable_ascii)

    @model_validator(mode="after")
    def _no_explicit_null(self):
        """A field that is sent must carry a value: `{"min_stock": null}` used to be written to the row and then
        broke the medicines list for everybody. Leave a field out to keep it unchanged."""
        for name in self.model_fields_set:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class BatchCreate(_Base):
    medicine_id: int
    branch_id: int
    supplier_id: Optional[int] = None
    batch_number: str = Field(min_length=1, max_length=80)
    manufacture_date: Optional[date] = None
    expiry_date: date
    quantity: int = Field(gt=0, le=MAX_UNITS)
    purchase_price: float = Field(ge=0, le=MAX_MONEY, allow_inf_nan=False)
    selling_price: Optional[float] = Field(default=None, ge=0, le=MAX_MONEY, allow_inf_nan=False)

    _trim = field_validator("batch_number", mode="after")(_strip_required)


class BatchExpiryCorrect(_Base):
    """A correction to a batch's expiry - the field that decides whether the stock may be sold."""

    expiry_date: date
    manufacture_date: Optional[date] = None


class StockAdjustmentIn(_Base):
    medicine_id: int
    batch_id: Optional[int] = None
    branch_id: int
    movement_type: str = Field(max_length=40)
    quantity: int = Field(gt=0, le=MAX_UNITS)
    reason: str = Field(default="", max_length=255)


class StocktakeItemIn(_Base):
    batch_id: int
    physical_quantity: int = Field(ge=0, le=MAX_UNITS)
    expected_quantity: Optional[int] = Field(default=None, ge=0, le=MAX_UNITS)  # the system quantity the screen showed
    # the opened box's tablets, when the screen counted them: None keeps the previous behaviour (loose units untouched)
    physical_loose: Optional[int] = Field(default=None, ge=0, le=MAX_UNITS)
    expected_loose: Optional[int] = Field(default=None, ge=0, le=MAX_UNITS)
    reason: str = Field(default="Physical stocktake count", max_length=255)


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

    @field_validator("name_en", "name_ar", mode="after")
    @classmethod
    def _trim_present(cls, v):
        return _strip_required(cls, v) if v is not None else v


class StockTransferCreate(_Base):
    from_branch_id: int
    to_branch_id: int
    medicine_id: int
    quantity: int = Field(gt=0, le=MAX_UNITS)
    # boxes by default, so every existing caller keeps its meaning; tablets for a lot left as an opened box
    unit: Literal["box", "tablet"] = "box"
    notes: str = Field(default="", max_length=255)


class ControlledDispensingIn(_Base):
    sale_id: int
    medicine_id: int
    prescription_no: str = Field(min_length=1, max_length=60)
    patient_name: str = Field(min_length=1, max_length=140)
    patient_national_id: str = Field(min_length=14, max_length=14, pattern=r"^[0-9]{14}$")
    prescriber_name: str = Field(min_length=1, max_length=140)
    prescriber_license: str = Field(default="", max_length=60)
    _trim = field_validator("prescription_no", "patient_name", "prescriber_name", mode="after")(_strip_required)
    _digits = field_validator("patient_national_id", mode="before")(_ascii_digits_id)


class RecallCreate(_Base):
    medicine_id: int
    batch_number: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="", max_length=255)


class RecallClose(_Base):
    action: Literal["release", "keep"]
