"""Customers and delivery drivers: HTTP routes only. The rules live in `app.modules.customers.customers_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from app.core.guards import export_guard_dependency
from app.core.i18n import translate_detail, wants_arabic
from app.shared.pagination import MAX_LIMIT
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.security import get_current_user
from app.models import User
from app.modules.customers import account_service, customers_merge, customers_service as svc
from app.modules.customers.customers_schemas import CustomerMergeIn, CustomerPaymentIn, CustomerWriteOffIn, DriverIn
from app.schemas import CustomerCreate, CustomerUpdate

router = APIRouter()


@router.get("/api/customers")
def list_customers(
    search: str = Query(default=""),
    limit: Optional[int] = Query(default=None, ge=1, le=MAX_LIMIT),  # no limit = the whole list, which the POS picker filters client side
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return svc.list_customers(db, current_user, search, limit, offset)


@router.get("/api/customers/recent")
def recent_customers(
    limit: int = Query(default=8, ge=1, le=20),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return svc.recent_customers(db, current_user, limit)


@router.post("/api/customers")
def create_customer(
    payload: CustomerCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return svc.create_customer(db, current_user, payload)


@router.post("/api/customers/merge/preview")
def preview_customer_merge(payload: CustomerMergeIn, db: Session = Depends(get_db),
                           current_user: User = Depends(get_current_user)):
    """Both cards and exactly what the merge would move. Admin only; reading it changes nothing."""
    return customers_merge.preview(db, current_user, payload.source_id, payload.target_id)


@router.post("/api/customers/merge")
def merge_customer_cards(payload: CustomerMergeIn, db: Session = Depends(get_db),
                         current_user: User = Depends(get_current_user)):
    """Join the source card into the target. Refused unless it carries the snapshot of the preview."""
    return customers_merge.merge(db, current_user, payload.source_id, payload.target_id, payload.snapshot)


@router.put("/api/customers/{customer_id}")
def update_customer(
    customer_id: int,
    payload: CustomerUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    if_match: Optional[str] = Header(default=None),
):
    return svc.update_customer(db, current_user, customer_id, payload, if_match)


@router.delete("/api/customers/{customer_id}")
def delete_customer(
    customer_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    if_match: Optional[str] = Header(default=None),
):
    out = svc.delete_customer(db, current_user, customer_id, if_match)
    # The answer is a 200 either way, so the reason travels in the body and is translated here rather than
    # by the exception handler (which only sees errors).
    if out.get("detail") and wants_arabic(request):
        out["detail"] = translate_detail(out["detail"])
    return out


@router.get("/api/customers/{customer_id}/purchases")
def customer_purchases(
    customer_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return svc.customer_purchases(db, current_user, customer_id)


@router.post("/api/customers/{customer_id}/payments")
def customer_pay_debt(
    customer_id: int,
    payload: CustomerPaymentIn,
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return account_service.record_payment(db, customer_id, payload, current_user, idempotency_key_header)


@router.get("/api/customers/{customer_id}/payments")
def customer_payments(customer_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return account_service.list_payments(db, customer_id, current_user)


@router.post("/api/customers/{customer_id}/write-off")
def customer_write_off(customer_id: int, payload: CustomerWriteOffIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Owner only: give up on part or all of the debt, with a reason, so the card, the statement and the books agree."""
    return account_service.write_off_debt(db, customer_id, payload, current_user)


@router.get("/api/customers/{customer_id}/write-offs")
def customer_write_offs(customer_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return account_service.list_write_offs(db, customer_id, current_user)


@router.get("/api/customers/aging")
def customers_aging(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Receivables by age, in the same shape and buckets as the supplier payables aging: `customers`,
    `total_outstanding`, and per row `debt_balance` (stored) with `net_balance` derived beside it. A customer who owes with
    no open invoice behind the balance appears with that balance in the current bucket rather than disappearing."""
    return account_service.customer_aging(db, current_user)


@router.get("/api/customers/{customer_id}/open-invoices")
def customer_open_invoices(customer_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """What is still open on each invoice, and how many days late it is - the number a payment is applied to."""
    return account_service.open_invoices(db, customer_id, current_user)


@router.get("/api/customers/{customer_id}/statement")
def customer_statement(
    customer_id: int,
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return account_service.statement(db, customer_id, date_from, date_to, current_user)


@router.get("/api/customers/{customer_id}/statement.pdf", dependencies=[Depends(export_guard_dependency)])
def customer_statement_pdf(
    customer_id: int,
    date_from: Optional[str] = Query(default=None, alias="from"),
    date_to: Optional[str] = Query(default=None, alias="to"),
    lang: str = Query(default="ar"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The statement the pharmacist hands the customer: the screen's numbers, printed in Arabic by default."""
    pdf_bytes = account_service.statement_pdf(db, customer_id, date_from, date_to, lang, current_user)
    return Response(content=pdf_bytes, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="customer-{customer_id}-statement.pdf"'})


@router.get("/api/drivers")
def list_drivers(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    if current_user.role == "delivery":  # a driver has his own queue; the other drivers' names and phones are not his to read
        raise ApiError(403, "role_forbidden", "Permission denied.")
    return svc.list_drivers(db)


@router.post("/api/drivers/sync")
def sync_drivers(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return svc.sync_drivers(db, current_user)


@router.post("/api/drivers")
def create_driver(payload: DriverIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return svc.create_driver(db, current_user, payload)


@router.put("/api/drivers/{driver_id}")
def update_driver(driver_id: int, payload: DriverIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return svc.update_driver(db, current_user, driver_id, payload)


@router.get("/api/customers/{customer_id}")
def get_customer(customer_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """One customer by id, or 404. Declared after /recent and the /merge routes so those still win the path."""
    return svc.get_customer(db, current_user, customer_id)

