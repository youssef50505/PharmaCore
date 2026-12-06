"""Return invoices: HTTP routes only. The rules live in `app.modules.pos.returns_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel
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
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.create_return(db, current_user, sale_id, payload, idempotency_key_header)


@router.post("/api/sales/{sale_id}/return-preview")
def preview_return(
    sale_id: int,
    payload: SaleReturnCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.preview_return(db, current_user, sale_id, payload)


@router.post("/api/returns")
def create_return_invoice(
    payload: ReturnInvoiceCreate,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.create_return_invoice(db, current_user, payload, idempotency_key_header)


@router.get("/api/returns/{return_id}/receipt/pdf")
def download_return_receipt_pdf(
    return_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.download_return_receipt_pdf(return_id=return_id, db=db, current_user=current_user)


@router.get("/api/returns")
def list_returns(
    sale_id: Optional[int] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.list_returns(db, current_user, sale_id, limit)


@router.get("/api/returns/{return_id}")
def get_return(
    return_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    """One return by id, or 404. Declared after /{return_id}/receipt/pdf so that path still wins."""
    return returns_service.get_return(return_id=return_id, db=db, current_user=current_user)


class ReturnRequestDecision(BaseModel):
    note: str = ""


@router.get("/api/return-approval-requests")
def list_return_approval_requests(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    """Returns above the owner's limit waiting for a decision. The owner sees them all; anyone else, their own."""
    return returns_service.list_return_approval_requests(db, current_user, status, limit)


@router.post("/api/return-approval-requests/{request_id}/approve")
def approve_return_approval_request(
    request_id: int,
    payload: Optional[ReturnRequestDecision] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.approve_return_approval_request(db, current_user, request_id, (payload.note if payload else ""))


@router.post("/api/return-approval-requests/{request_id}/reject")
def reject_return_approval_request(
    request_id: int,
    payload: ReturnRequestDecision,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(RETURN_ROLES)),
):
    return returns_service.reject_return_approval_request(db, current_user, request_id, payload.note)
