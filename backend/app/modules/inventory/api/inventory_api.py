"""HTTP routes only: the logic lives in `app.modules.inventory.stock_service`."""

from datetime import date
from typing import List, Optional
from app.shared.pagination import MAX_LIMIT
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session
from app.core.access import require_page, require_page_roles
from app.core.database import get_db
from app.models import User
from app.schemas import StockAdjustmentIn, StocktakeItemIn
from app.core.security import require_roles
from app.shared.services import sanitize_csv_cell
from app.modules.inventory import expiry_discounts, ledger_report, stock_service


from app.modules.inventory.stock_service import (  # noqa: F401  (names other modules and tests import from here)
    batch_sell_price as _batch_sell_price,
    reorder_suggestions as _reorder_suggestions,
    overview_batch_row as _overview_batch_row,
    movement_row as _movement_row,
    recent_movements as _recent_movements,
)

router = APIRouter()


@router.get("/api/inventory/overview")
def inventory_overview(
    branch_id: Optional[int] = Query(default=None),
    batch_limit: int = Query(default=stock_service.DEFAULT_BATCH_PAGE, ge=1, le=MAX_LIMIT),
    batch_offset: int = Query(default=0, ge=0),
    batch_search: str = Query(default="", max_length=100),
    batch_status: str = Query(default="all", pattern="^(all|active|expired|depleted|disposed|returned)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("inventory")),
):
    return stock_service.inventory_overview(
        branch_id=branch_id, db=db, current_user=current_user,
        batch_limit=batch_limit, batch_offset=batch_offset, batch_search=batch_search, batch_status=batch_status,
    )


@router.get("/api/inventory/stock-ledger")
def stock_ledger(
    branch_id: Optional[int] = Query(default=None),
    medicine_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    q: str = Query(default="", max_length=100),
    limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("stockledger", ["admin", "pharmacist", "inventory_manager"])),
):
    """Opening, movements by kind and closing quantity per medicine for a period (default: this month, all branches)."""
    return ledger_report.stock_ledger(db, current_user, branch_id, medicine_id, date_from, date_to, q, limit, offset)


_AR_KINDS = {"received": "وارد", "sold": "مبيعات", "customer_returned": "مرتجع عميل", "supplier_returned": "مرتجع للمورد",
             "counted": "جرد", "adjusted": "تسويات", "disposed": "إتلاف", "transferred_in": "تحويل داخل",
             "transferred_out": "تحويل خارج", "other": "أخرى"}


@router.get("/api/inventory/stock-ledger/export")
def stock_ledger_export(
    branch_id: Optional[int] = Query(default=None),
    medicine_id: Optional[int] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    q: str = Query(default="", max_length=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("stockledger", ["admin", "pharmacist", "inventory_manager"])),
):
    """The same ledger as a CSV download (UTF-8 with BOM, Arabic headers): every row of the period, no paging."""
    data = ledger_report.stock_ledger(db, current_user, branch_id, medicine_id, date_from, date_to, q, 1_000_000, 0)
    kinds = list(ledger_report.KINDS) + ["other"]
    has_now = any("on_hand_now" in r for r in data["rows"])
    headers = ["الدواء", "الباركود", "أول المدة"] + [_AR_KINDS[k] for k in kinds] + ["آخر المدة"] \
        + (["الموجود الآن", "الفرق"] if has_now else [])

    def line(cells) -> str:
        return ",".join('"' + str(sanitize_csv_cell(c)).replace('"', '""') + '"' for c in cells)

    lines = [line(headers)]
    for r in data["rows"]:
        cells = [r["medicine_name_ar"] or r["medicine_name_en"], r["barcode"] or "", r["opening"]]
        cells += [r[k] for k in kinds] + [r["closing"]]
        if has_now:
            cells += [r.get("on_hand_now", 0), r.get("difference", 0)]
        lines.append(line(cells))
    body = ("\ufeff" + "\n".join(lines)).encode("utf-8")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=pharmacore_stock_ledger.csv"},
    )


@router.get("/api/inventory/expiry-discounts")
def expiry_discounts_list(
    days: int = Query(default=90, ge=1, le=365),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("inventory", ["admin", "pharmacist", "inventory_manager"])),
):
    """Batches expiring within `days` that recent sales will not clear, with a suggested discount (suggestion only)."""
    return expiry_discounts.suggestions(db, current_user, days, branch_id)


@router.post("/api/inventory/adjust")
def adjust_inventory(
    payload: StockAdjustmentIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("inventory", ["admin", "pharmacist", "inventory_manager"])),
):
    return stock_service.adjust_inventory(payload=payload, db=db, current_user=current_user)


@router.post("/api/inventory/stocktake")
def apply_stocktake(
    items: List[StocktakeItemIn],
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("inventory", ["admin", "inventory_manager", "pharmacist"])),
):
    return stock_service.apply_stocktake(items=items, db=db, current_user=current_user)


@router.get("/api/inventory/stocktakes")
def list_stocktakes(
    response: Response,
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("inventory", ["admin", "inventory_manager", "pharmacist"])),
):
    return stock_service.list_stocktakes(response=response, branch_id=branch_id, limit=limit, offset=offset, db=db, current_user=current_user)


@router.get("/api/inventory/stocktakes/{session_id}")
def get_stocktake(
    session_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("inventory", ["admin", "inventory_manager", "pharmacist"])),
):
    return stock_service.get_stocktake(session_id=session_id, db=db, current_user=current_user)


@router.get("/api/expirations")
def list_expirations(
    response: Response,
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=500, ge=1, le=MAX_LIMIT),  # same default page as the medicines list; a client omitting it gets the first page, not the whole set
    offset: int = Query(default=0, ge=0),
    days: Optional[int] = Query(default=None, ge=0, le=3650),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("expirations")),
):
    return stock_service.list_expirations(response=response, branch_id=branch_id, limit=limit, offset=offset, days=days, db=db, current_user=current_user)


@router.get("/api/expirations/suppliers")
def expiration_supplier_options(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("expirations", ["admin", "pharmacist", "inventory_manager"])),
):
    """The suppliers this page may name when a lot has none (#1922).

    Its own route, on the expirations page's own roles: the purchasing supplier list needs the suppliers page, and
    the pharmacist handling expired stock does not always have it.
    """
    return stock_service.supplier_options(db=db)


@router.post("/api/expirations/{batch_id}/action")
def handle_expired_batch(
    batch_id: int,
    action: str = Query(pattern="^(dispose|return_supplier)$"),
    reason: str = Query(default=""),
    supplier_id: Optional[int] = Query(default=None),  # required when the lot has no supplier of its own
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("expirations", ["admin", "pharmacist", "inventory_manager"])),
):
    return stock_service.handle_expired_batch(batch_id=batch_id, action=action, reason=reason, supplier_id=supplier_id,
                                              db=db, current_user=current_user)
