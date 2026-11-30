"""Delivery orders: HTTP routes only. The rules live in `app.modules.pos.delivery_service`."""

from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models import User
from app.modules.pos import delivery_service
from app.modules.pos.schemas import DeliveryAssignIn, DeliveryCompleteIn, DeliveryRemitIn

router = APIRouter()


@router.get("/api/delivery/queue")
def delivery_queue(
    branch_id: int = Query(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.queue(db, branch_id, current_user)


@router.get("/api/sales/{sale_id}/delivery")
def delivery_history(
    sale_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.history(db, sale_id, current_user)


@router.post("/api/sales/{sale_id}/delivery/assign")
def delivery_assign(
    sale_id: int,
    payload: DeliveryAssignIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.assign(db, sale_id, payload.driver_id, payload.note, current_user)


@router.post("/api/sales/{sale_id}/delivery/start")
def delivery_start(
    sale_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.start(db, sale_id, current_user)


@router.post("/api/sales/{sale_id}/delivery/deliver")
def delivery_deliver(
    sale_id: int,
    payload: DeliveryCompleteIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.deliver(db, sale_id, payload.collected_amount, payload.note, current_user)


@router.post("/api/sales/{sale_id}/delivery/remit")
def delivery_remit(
    sale_id: int,
    payload: DeliveryRemitIn,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The driver's cash comes into a drawer. Until this happens the invoice is not drawer cash."""
    return delivery_service.remit(db, sale_id, payload.amount, payload.note, current_user, idempotency_key_header)


@router.post("/api/sales/{sale_id}/delivery/fail")
def delivery_fail(
    sale_id: int,
    payload: DeliveryCompleteIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.fail(db, sale_id, payload.note, current_user)


@router.post("/api/sales/{sale_id}/delivery/cancel")
def delivery_cancel(
    sale_id: int,
    payload: DeliveryCompleteIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return delivery_service.cancel(db, sale_id, payload.note, current_user)
