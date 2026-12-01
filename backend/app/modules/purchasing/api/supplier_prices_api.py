"""Supplier price list routes: the logic lives in `app.modules.purchasing.supplier_prices_service`."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.access import require_page_roles
from app.models import User
from app.modules.purchasing import supplier_prices_service as svc
from app.schemas import SupplierPricesUpdate

router = APIRouter()
_ROLES = ["admin", "pharmacist", "inventory_manager"]


@router.get("/api/suppliers/{supplier_id}/prices")
def list_prices(supplier_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("suppliers", _ROLES))):
    return svc.list_prices(db, supplier_id)


@router.put("/api/suppliers/{supplier_id}/prices")
def save_prices(supplier_id: int, payload: SupplierPricesUpdate, db: Session = Depends(get_db),
                current_user: User = Depends(require_page_roles("suppliers", _ROLES))):
    return svc.upsert_prices(db, current_user, supplier_id, payload)


@router.delete("/api/suppliers/{supplier_id}/prices/{medicine_id}")
def delete_price(supplier_id: int, medicine_id: int, db: Session = Depends(get_db),
                 current_user: User = Depends(require_page_roles("suppliers", _ROLES))):
    return svc.delete_price(db, current_user, supplier_id, medicine_id)


@router.get("/api/purchases/price-compare")
def price_compare(medicine_id: int = Query(...), db: Session = Depends(get_db),
                  current_user: User = Depends(require_page_roles("suppliers", _ROLES))):
    return svc.compare(db, medicine_id)
