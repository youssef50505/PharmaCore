import re
from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator
from app.schemas.common import MAX_MONEY, WEEKDAY_NAMES, _Base, _check_phone, _clean_weekly_off, _strip_required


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
    controlled_class: Literal['', 'narcotic', 'psychotropic'] = ''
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
    controlled_class: Optional[Literal['', 'narcotic', 'psychotropic']] = None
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


class ControlledDispensingIn(_Base):
    sale_id: int
    medicine_id: int
    prescription_no: str = Field(min_length=1, max_length=60)
    patient_name: str = Field(min_length=1, max_length=140)
    patient_national_id: str = Field(min_length=14, max_length=14, pattern=r"^\d{14}$")
    prescriber_name: str = Field(min_length=1, max_length=140)
    prescriber_license: str = Field(default="", max_length=60)


class RecallCreate(_Base):
    medicine_id: int
    batch_number: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="", max_length=255)


class RecallClose(_Base):
    action: Literal["release", "keep"]
