"""Routes for transfers that travel (ship, confirm receipt, cancel): the logic lives in `app.modules.inventory.transit_service`."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.access import require_page_roles
from app.core.database import get_db
from app.models import User
from app.modules.inventory import transit_service
from app.schemas import StockTransferCreate
from app.shared.pagination import MAX_LIMIT

router = APIRouter()
_ROLES = ["admin", "inventory_manager", "pharmacist"]


@router.get("/api/transfers/in-transit")
def in_transit(
    limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("transfers", _ROLES)),
):
    return transit_service.in_transit(db, current_user, limit, offset)


@router.post("/api/transfers/ship")
def ship_transfer(
    payload: StockTransferCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("transfers", _ROLES)),
):
    return transit_service.ship(db, current_user, payload)


@router.post("/api/transfers/{transfer_id}/receive")
def receive_transfer(
    transfer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("transfers", _ROLES)),
):
    return transit_service.receive(db, current_user, transfer_id)


@router.post("/api/transfers/{transfer_id}/cancel")
def cancel_transfer(
    transfer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("transfers", _ROLES)),
):
    return transit_service.cancel(db, current_user, transfer_id)
