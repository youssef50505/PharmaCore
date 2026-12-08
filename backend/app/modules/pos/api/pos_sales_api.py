"""HTTP routes only: the logic lives in `app.modules.pos.sales_service`."""

from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models import (
    User,
)
from app.modules.pos.schemas import ReceiptPrintIn
from app.schemas import RefundIn, SaleCreate
from app.core.security import get_current_user, require_roles
from app.modules.pos import sales_service


from app.modules.pos.sales_service import (  # noqa: F401  (names other modules and tests import from here)
    serialize_sale as _serialize_sale,
    SALE_PAYMENT_METHODS,
)

router = APIRouter()


@router.post("/api/sales")
def create_sale(
    response: Response,
    payload: SaleCreate,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier"])),
):
    return sales_service.create_sale(payload=payload, idempotency_key_header=idempotency_key_header, db=db, current_user=current_user, response=response)


@router.get("/api/sales")
def list_sales(
    response: Response,
    branch_id: Optional[int] = Query(default=None),
    status: str = Query(default=""),
    # one box on the counter: the invoice number, or the customer's name, or their phone (#1949). One parameter, not
    # three, because the person at the till has one thing in their hand and the caller should not have to pick a field.
    q: str = Query(default="", max_length=120),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier", "inventory_manager"])),
):
    return sales_service.list_sales(response=response, branch_id=branch_id, status=status, q=q, date_from=date_from,
                                    date_to=date_to, limit=limit, offset=offset, db=db, current_user=current_user)


@router.post("/api/sales/{sale_id}/refund")
def refund_sale(
    sale_id: int,
    body: Optional[RefundIn] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier"])),
):
    # the whole invoice goes back, so the body carries a reason and nothing else: a caller sending `items` or
    # `amount` is asking for a partial refund, which lives on /api/sales/{id}/returns (#2133)
    return sales_service.refund_sale(sale_id=sale_id, db=db, current_user=current_user,
                                     reason=body.reason if body else None)


@router.get("/api/sales/line-price")
def line_price(
    medicine_id: int = Query(...),
    branch_id: int = Query(...),
    quantity: int = Query(...),
    unit: str = Query(default="box"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier", "shift_manager"])),
):
    """The price the till will actually be charged for this line, read from the server's own rule."""
    return sales_service.preview_line_price(db, current_user, medicine_id, branch_id, quantity, unit)


@router.get("/api/sales/{sale_id}/receipt/pdf")
def download_sale_receipt_pdf(
    sale_id: int,
    lang: Optional[str] = Query(default=None, pattern="^(en|ar)$"),
    copy: bool = Query(default=False, description="Mark the paper as a copy (the second and later prints are always copies)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return sales_service.download_sale_receipt_pdf(sale_id=sale_id, db=db, current_user=current_user, lang=lang,
                                                   copy=copy)


@router.post("/api/sales/{sale_id}/receipt-print")
def record_receipt_print(
    sale_id: int,
    payload: ReceiptPrintIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "cashier", "shift_manager"])),
):
    """Record that this invoice's receipt was printed. A reprint carries the copy marker and never opens the drawer."""
    return sales_service.record_receipt_print(sale_id, payload.copies, payload.reprint, db, current_user)
