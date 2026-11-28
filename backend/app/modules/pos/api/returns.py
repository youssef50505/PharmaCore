"""Return invoices: HTTP routes only. The rules live in `app.modules.pos.returns_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_roles
from app.models import User
from app.modules.pos import returns_service
from app.modules.pos.returns_service import RETURN_ROLES
from app.schemas import ReturnInvoiceCreate, SaleReturnCreate

router = APIRouter()


@router.post("/api/sales/{sale_id}/returns")
def create_return(
    sale_id: int,
    payload: SaleReturnCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.create_return(db, current_user, sale_id, payload)


@router.post("/api/returns")
def create_return_invoice(
    payload: ReturnInvoiceCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.create_return_invoice(db, current_user, payload)


@router.get("/api/returns")
def list_returns(
    sale_id: Optional[int] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.list_returns(db, current_user, sale_id, limit)
