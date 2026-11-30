"""Domain-split Pydantic request/response schemas package.

Re-exports ``BaseModel``, ``_Base``, ``MAX_MONEY``, helpers, and all schemas
for backwards-compatible ``from app.schemas import ...`` imports as well as
direct domain submodule imports.
"""
from pydantic import BaseModel

from app.schemas.common import (
    MAX_MONEY,
    WEEKDAY_NAMES,
    _Base,
    _check_phone,
    _clean_weekly_off,
    _strip_required,
)
from app.schemas.auth_users import (
    CONTRACT_TYPES,
    ChangePasswordRequest,
    LoginRequest,
    PermissionOverridesUpdate,
    UserCreate,
    UserUpdate,
)
from app.schemas.catalog_inventory import (
    BatchCreate,
    BranchCreate,
    BranchUpdate,
    MedicineCreate,
    MedicineUpdate,
    StockAdjustmentIn,
    StockTransferCreate,
    StocktakeItemIn,
    ControlledDispensingIn,
    RecallClose,
    RecallCreate,
)
from app.schemas.sales_customers import (
    CustomerCreate,
    CustomerUpdate,
    ReturnInvoiceCreate,
    ReturnInvoiceLine,
    ReturnLine,
    SaleCreate,
    SaleItemIn,
    SaleReturnCreate,
    ShiftClose,
    ShiftHandoverIn,
    ShiftOpen,
    ShiftReopen,
)
from app.schemas.purchasing_finance import (
    ExpenseCreate,
    PurchaseOrderCreate,
    PurchaseOrderItemIn,
    ReceivePOItemIn,
    ReceivePORequest,
    SupplierCreate,
    SupplierPaymentIn,
    SupplierPriceIn,
    SupplierPricesUpdate,
    SupplierReturnIn,
    SupplierUpdate,
)
from app.schemas.hr import AttendanceCorrection, PayrollBonusIn
from app.schemas.platform import SettingsUpdate

__all__ = [
    "BaseModel",
    "WEEKDAY_NAMES",
    "_clean_weekly_off",
    "MAX_MONEY",
    "_Base",
    "_strip_required",
    "_check_phone",
    "LoginRequest",
    "ChangePasswordRequest",
    "UserCreate",
    "CONTRACT_TYPES",
    "UserUpdate",
    "PermissionOverridesUpdate",
    "MedicineCreate",
    "MedicineUpdate",
    "BatchCreate",
    "StockAdjustmentIn",
    "StocktakeItemIn",
    "ControlledDispensingIn",
    "RecallClose",
    "RecallCreate",
    "BranchCreate",
    "BranchUpdate",
    "StockTransferCreate",
    "SaleItemIn",
    "SaleCreate",
    "CustomerCreate",
    "CustomerUpdate",
    "ShiftOpen",
    "ShiftReopen",
    "ShiftClose",
    "ShiftHandoverIn",
    "ReturnLine",
    "SaleReturnCreate",
    "ReturnInvoiceLine",
    "ReturnInvoiceCreate",
    "SupplierCreate",
    "SupplierUpdate",
    "PurchaseOrderItemIn",
    "PurchaseOrderCreate",
    "ReceivePOItemIn",
    "ReceivePORequest",
    "SupplierReturnIn",
    "SupplierPaymentIn",
    "SupplierPriceIn",
    "SupplierPricesUpdate",
    "ExpenseCreate",
    "AttendanceCorrection",
    "PayrollBonusIn",
    "SettingsUpdate",
]
