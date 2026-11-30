"""HTTP routes only: the logic lives in `app.modules.purchasing.purchases_service`."""

from typing import Optional
from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session
from app.core.errors import ApiError
from app.shared.pagination import MAX_LIMIT
from app.core.database import get_db
from app.models import (
    User,
)
from app.core.permissions import can_purchase
from app.schemas import PurchaseOrderCreate, ReceivePORequest
from app.core.security import get_current_user, require_roles
from app.shared.services import (
    get_settings_dict,
)
from app.core.access import require_page
from app.modules.purchasing import purchases_service


from app.modules.purchasing.purchases_service import (  # noqa: F401  (names other modules and tests import from here)
    po_received_value as _po_received_value,
    compute_payables_aging as _payables_aging,
    BUCKET_KEYS,
)

router = APIRouter()


def require_purchase_access(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> User:
    """Create and receive purchase orders: purchasing staff, plus assistants when the owner enables it in settings."""
    if not can_purchase(current_user, get_settings_dict(db)):
        raise ApiError(403, "purchasing_forbidden", "Permission denied. You do not have purchasing access.")
    return current_user


@router.get("/api/purchases/payables-aging")
def payables_aging(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    return purchases_service.payables_aging(db=db, current_user=current_user)


@router.get("/api/purchases")
def list_purchase_orders(
    response: Response,
    branch_id: Optional[int] = Query(default=None),
    limit: int = Query(default=purchases_service.DEFAULT_PO_PAGE, ge=1, le=MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    status: str = Query(default="", max_length=80),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    return purchases_service.list_purchase_orders(
        branch_id=branch_id, db=db, current_user=current_user, response=response, limit=limit, offset=offset, status=status,
    )


@router.post("/api/purchases")
def create_purchase_order(
    payload: PurchaseOrderCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_purchase_access),
):
    return purchases_service.create_purchase_order(payload=payload, db=db, current_user=current_user)


@router.post("/api/purchases/{po_id}/receive")
def receive_purchase_order(
    po_id: int,
    payload: ReceivePORequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_purchase_access),
):
    return purchases_service.receive_purchase_order(po_id=po_id, payload=payload, db=db, current_user=current_user)


@router.post("/api/purchases/{po_id}/cancel")
def cancel_purchase_order(
    po_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
):
    return purchases_service.cancel_purchase_order(po_id=po_id, db=db, current_user=current_user)


@router.post("/api/purchases/{po_id}/approve")
def approve_purchase_order(
    po_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return purchases_service.approve_purchase_order(po_id=po_id, db=db, current_user=current_user)
