"""ETA e-receipt endpoints: readiness, status and receipt preview."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.permissions import role_of
from app.models import User
from app.core.security import get_current_user, log_denied, require_roles
from app.modules.finance import einvoice_service as svc
from app.modules.finance.einvoice_service import ETA_STATUS_BUCKETS  # noqa: F401  (kept importable from the router)
from app.modules.finance.einvoice_service import _resolve_branch  # noqa: F401  (kept importable from the router)

router = APIRouter()

EINVOICE_ROLES = ("admin", "pharmacist")
# The till prints the slip, so the person at the till has to be able to read what the slip carries (#1773). The queue,
# the status and the re-issue stay with the owner: this tuple is only for the sale's and the return's paper payload.
#
# The role is checked as stored, NOT through ROLE_ALIASES. A cashier is stored as "assistant" (permissions.MERGED_ROLES
# maps cashier -> assistant, and the alias maps assistant -> cashier), so a set that expanded through aliases admitted
# the assistant back in through the "cashier" name, and a set that left "assistant" out stopped the till printing its
# own QR and UUID - the very complaint #1773 opened. "cashier" is named too because a User row may store it directly
# (MERGED_ROLES folds it into "assistant" on read, but not every row is written by the seed). Delivery and every other
# role stay out.
SLIP_ROLES = ("admin", "pharmacist", "assistant", "cashier", "shift_manager")


def require_slip_role(request: Request, current_user: User = Depends(get_current_user)) -> User:
    """Who may read a sale's or a return's e-receipt payload: the roles that print the paper, checked as stored."""
    if role_of(current_user) not in SLIP_ROLES:
        log_denied(current_user, request, "slip payload role")
        raise ApiError(403, "role_forbidden", "Permission denied. Required role: " + ", ".join(SLIP_ROLES))
    return current_user


@router.get("/api/einvoice/status")
def get_einvoice_status(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    return svc.einvoice_status(db, branch_id, current_user)


@router.get("/api/einvoice/queue")
def list_queue(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    return svc.list_queue(db, status, limit, branch_id, current_user)


@router.post("/api/einvoice/queue/{outbox_id}/reissue")
def reissue_receipt(
    outbox_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Re-issue an invalid receipt after the cause was fixed. The old row is kept as superseded."""
    return svc.reissue_receipt(db, outbox_id, request, current_user)


@router.post("/api/einvoice/run-now")
def run_now(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Run one queue cycle right away (the background worker does the same on a timer)."""
    return svc.run_now(db, request, current_user)


@router.get("/api/einvoice/returns/{return_id}/payload")
def get_return_einvoice_payload(
    return_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_slip_role),
):
    """The return voucher's e-invoice block: the return's own UUID, its QR, the seller identity and the caption.

    A return is a document of its own at ETA (#1774), so the paper the customer takes home has to carry the return's
    UUID. Same roles as the sale's payload: the cashier who hands over the voucher prints it (#1827).
    """
    return svc.return_payload(db, return_id, current_user)


@router.get("/api/einvoice/sales/{sale_id}/payload")
def get_sale_einvoice_payload(
    sale_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_slip_role),
):
    """Preview of the ETA receipt for a sale. The real chain value (previousUUID) is set when it is queued."""
    return svc.sale_payload(db, sale_id, request, current_user)
