"""HTTP routes only: the logic lives in `app.modules.purchasing.suppliers_service`."""

from typing import Optional
from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.models import (
    User,
)
from app.schemas import SupplierCreate, SupplierPaymentIn, SupplierReturnIn, SupplierUpdate
from app.core.access import require_page, require_page_roles
from app.core.security import require_roles
from app.modules.purchasing import suppliers_service


from app.modules.purchasing.suppliers_service import (  # noqa: F401  (names other modules and tests import from here)
    SUPPLIER_EDITABLE as _SUPPLIER_EDITABLE,
    row_with_etag as _row_with_etag,
    supplier_etag,
)

router = APIRouter()


@router.get("/api/suppliers")
def list_suppliers(
    response: Response,
    include_inactive: bool = Query(default=False),
    limit: Optional[int] = Query(default=None, ge=0),
    offset: int = Query(default=0, ge=0),
    q: Optional[str] = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    """One page of suppliers; X-Total-Count says how many match so a caller can page or show "N of M"."""
    rows, total = suppliers_service.list_suppliers(
        include_inactive=include_inactive, db=db, current_user=current_user, limit=limit, offset=offset, search=q
    )
    response.headers["X-Total-Count"] = str(total)
    return rows


@router.get("/api/suppliers/payables-summary")
def payables_summary(
    db: Session = Depends(get_db),
    # supplier money stays owner-only, the same rule as /api/purchases/payables-aging
    current_user: User = Depends(require_roles(["admin"])),
):
    """Total supplier payables and how many suppliers carry them, counted over every supplier, not one page."""
    return suppliers_service.payables_summary(db=db)


@router.post("/api/suppliers")
def create_supplier(
    payload: SupplierCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("suppliers", ["admin", "inventory_manager"])),
):
    return suppliers_service.create_supplier(payload=payload, db=db, current_user=current_user)


@router.put("/api/suppliers/{supplier_id}")
def update_supplier(
    supplier_id: int,
    payload: SupplierUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("suppliers", ["admin", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    return suppliers_service.update_supplier(supplier_id=supplier_id, payload=payload, db=db, current_user=current_user, if_match=if_match)


@router.post("/api/suppliers/{supplier_id}/deactivate")
def deactivate_supplier(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("suppliers", ["admin", "inventory_manager"])),
):
    return suppliers_service.deactivate_supplier(supplier_id=supplier_id, db=db, current_user=current_user)


@router.post("/api/suppliers/{supplier_id}/reactivate")
def reactivate_supplier(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("suppliers", ["admin", "inventory_manager"])),
):
    return suppliers_service.reactivate_supplier(supplier_id=supplier_id, db=db, current_user=current_user)


@router.get("/api/suppliers/{supplier_id}/payments")
def list_supplier_payments(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    return suppliers_service.list_supplier_payments(supplier_id=supplier_id, db=db, current_user=current_user)


@router.post("/api/suppliers/{supplier_id}/returns")
def return_to_supplier(
    supplier_id: int,
    payload: SupplierReturnIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    """Return stock (recall, overstock, damaged) to the supplier that delivered it and issue a credit note."""
    return suppliers_service.return_to_supplier(supplier_id=supplier_id, payload=payload, db=db, current_user=current_user)


@router.get("/api/suppliers/{supplier_id}/returnable-batches")
def returnable_batches(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("suppliers", ["admin", "inventory_manager"])),
):
    return suppliers_service.returnable_batches(supplier_id=supplier_id, db=db, current_user=current_user)


@router.get("/api/suppliers/{supplier_id}/credit-notes")
def list_credit_notes(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    return suppliers_service.list_credit_notes(supplier_id=supplier_id, db=db, current_user=current_user)


@router.get("/api/suppliers/{supplier_id}/credit-notes/{credit_id}/pdf")
def credit_note_pdf(
    supplier_id: int,
    credit_id: int,
    lang: str = Query(default="en"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    """The credit note the supplier receives for stock sent back."""
    return suppliers_service.download_credit_note_pdf(
        supplier_id=supplier_id, credit_id=credit_id, lang=lang, db=db, current_user=current_user
    )


@router.get("/api/suppliers/{supplier_id}/statement")
def supplier_statement(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    return suppliers_service.supplier_statement(supplier_id=supplier_id, db=db, current_user=current_user)


@router.get("/api/suppliers/{supplier_id}/price-history")
def supplier_price_history(
    supplier_id: int,
    medicine_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    return suppliers_service.supplier_price_history(supplier_id=supplier_id, medicine_id=medicine_id, db=db, current_user=current_user)


@router.post("/api/suppliers/payments")
def record_supplier_payment(
    payload: SupplierPaymentIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),  # supplier money stays owner-only (owner decision)
):
    return suppliers_service.record_supplier_payment(payload=payload, db=db, current_user=current_user)


@router.get("/api/suppliers/{supplier_id}")
def get_supplier(
    supplier_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page("suppliers")),
):
    """One supplier by id, or 404. Declared after /payables-summary so that path still wins."""
    return suppliers_service.get_supplier(supplier_id, db, current_user)

