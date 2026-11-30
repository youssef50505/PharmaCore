"""Domain-split SQLAlchemy models package.

Re-exports ``Base``, column types, helpers, and all ORM models so callers can
continue importing either ``from app.models import User`` or directly from a
domain submodule (e.g. ``from app.models.sales_pos import Sale``).
"""
from app.core.database import Base
from app.models.base import Money, Price, local_now
from app.models.org_users import Branch, SequenceCounter, User
from app.models.catalog_inventory import (
    CatalogImportRun,
    Medicine,
    MedicineBatch,
    MedicineImage,
    MedicinePriceHistory,
    ShortageRequest,
    ControlledDispensing,
    StockMovement,
    StocktakeLine,
    StocktakeSession,
    StockTransfer,
    StockTransferLine,
)
from app.models.purchasing import (
    PurchaseOrder,
    PurchaseOrderItem,
    Supplier,
    SupplierCreditNote,
    SupplierPayment,
    SupplierPrice,
)
from app.models.sales_pos import (
    Customer,
    Driver,
    Sale,
    SaleItem,
    SalePayment,
    SaleReturn,
    SaleReturnItem,
)
from app.models.finance_shifts import (
    AccountingPeriodClose,
    CashOutRequest,
    Expense,
    OpeningBalance,
    Shift,
    ShiftCorrection,
    ShiftHandover,
    ShiftMember,
)
from app.models.hr_payroll import (
    AdvanceInstallment,
    Attendance,
    EmployeeAdvance,
    Leave,
    PayrollBonus,
    PayrollMonthLock,
    PayrollPayment,
    PayrollSnapshot,
    RotaEntry,
    SalaryHistory,
    WorkSession,
    _rota_constraint_ddl,
)
from app.models.eta_outbox import EtaOutbox, EtaPosChain
from app.models.eptts import EpttsEvent, SaleItemSerial
from app.models.system_audit import (
    AuditChainState,
    AuditLog,
    IdempotencyKey,
    LoginThrottle,
    Notification,
    RevokedToken,
    SystemSetting,
    _trgm_search_ddl,
)

__all__ = [
    "Base",
    "Money",
    "Price",
    "local_now",
    "SequenceCounter",
    "Branch",
    "User",
    "Medicine",
    "CatalogImportRun",
    "MedicinePriceHistory",
    "MedicineImage",
    "MedicineBatch",
    "ControlledDispensing",
    "StockMovement",
    "StocktakeLine",
    "StocktakeSession",
    "StockTransfer",
    "StockTransferLine",
    "ShortageRequest",
    "Supplier",
    "PurchaseOrder",
    "PurchaseOrderItem",
    "SupplierPayment",
    "SupplierPrice",
    "SupplierCreditNote",
    "Driver",
    "Customer",
    "Sale",
    "SaleItem",
    "SalePayment",
    "SaleReturn",
    "SaleReturnItem",
    "Expense",
    "AccountingPeriodClose",
    "OpeningBalance",
    "Shift",
    "ShiftCorrection",
    "ShiftMember",
    "ShiftHandover",
    "CashOutRequest",
    "SalaryHistory",
    "Leave",
    "Attendance",
    "WorkSession",
    "PayrollBonus",
    "PayrollMonthLock",
    "PayrollPayment",
    "PayrollSnapshot",
    "EmployeeAdvance",
    "AdvanceInstallment",
    "RotaEntry",
    "_rota_constraint_ddl",
    "Notification",
    "AuditLog",
    "AuditChainState",
    "LoginThrottle",
    "RevokedToken",
    "IdempotencyKey",
    "SystemSetting",
    "_trgm_search_ddl",
    "EtaOutbox",
    "EtaPosChain",
    "SaleItemSerial",
    "EpttsEvent",
]

# Registers the audit-seal before_insert listener (after attribution's stamp, by import order).
from app.core import audit_integrity as _audit_integrity  # noqa: E402,F401
