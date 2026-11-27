from fastapi import APIRouter

from app.modules.auth.api import auth_api
from app.modules.analytics.api import dashboard_api
from app.modules.catalog.api import medicines_api
from app.modules.pos.api import pos_sales_api
from app.modules.auth.api.auth_api import (
    FAILED_LOGIN_NOTE_CAP,
    FAILED_LOGIN_NOTE_WINDOW,
    _notify_failed_login,
    change_password,
    get_me,
    login,
    verify_password,
)
from app.modules.analytics.api.dashboard_api import (
    _dashboard_data,
    _my_sales_dashboard,
    _my_shift_dashboard,
    _own_shift_ids,
    _recent_transactions,
    _sales_chart,
    _shift_results,
    dashboard_summary,
)
from app.modules.catalog.api.medicines_api import (
    MAX_CSV_IMPORT_BYTES,
    MAX_IMAGE_BYTES,
    MEDICINES_DEFAULT_LIMIT,
    MEDICINES_MAX_LIMIT,
    _csv_cost_columns,
    _for_viewer,
    _update_medicine_locked,
    add_medicine_batch,
    create_medicine,
    deactivate_medicine,
    delete_medicine_image,
    export_medicines_csv,
    get_medicine_image,
    import_medicines_csv,
    list_medicines,
    lookup_medicine_by_barcode,
    medicine_history,
    set_medicine_image,
    update_medicine,
)
from app.modules.pos.api.pos_sales_api import (
    SALE_PAYMENT_METHODS,
    _serialize_sale,
    create_sale,
    download_sale_receipt_pdf,
    list_sales,
    refund_sale,
)

router = APIRouter()
router.include_router(auth_api.router)
router.include_router(dashboard_api.router)
router.include_router(medicines_api.router)
router.include_router(pos_sales_api.router)

__all__ = [
    "router",
    "FAILED_LOGIN_NOTE_WINDOW",
    "FAILED_LOGIN_NOTE_CAP",
    "_notify_failed_login",
    "verify_password",
    "login",
    "change_password",
    "get_me",
    "dashboard_summary",
    "_sales_chart",
    "_recent_transactions",
    "_own_shift_ids",
    "_shift_results",
    "_my_sales_dashboard",
    "_my_shift_dashboard",
    "_dashboard_data",
    "MEDICINES_DEFAULT_LIMIT",
    "MEDICINES_MAX_LIMIT",
    "MAX_IMAGE_BYTES",
    "MAX_CSV_IMPORT_BYTES",
    "_for_viewer",
    "list_medicines",
    "get_medicine_image",
    "set_medicine_image",
    "delete_medicine_image",
    "lookup_medicine_by_barcode",
    "_csv_cost_columns",
    "export_medicines_csv",
    "import_medicines_csv",
    "create_medicine",
    "update_medicine",
    "_update_medicine_locked",
    "deactivate_medicine",
    "add_medicine_batch",
    "medicine_history",
    "SALE_PAYMENT_METHODS",
    "create_sale",
    "_serialize_sale",
    "list_sales",
    "refund_sale",
    "download_sale_receipt_pdf",
]
