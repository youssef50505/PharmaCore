"""Branches and stock transfers: HTTP routes only. The rules live in `app.modules.inventory.branch_service`."""
from typing import Optional

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.core.access import require_page_roles
from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models import User
from app.modules.inventory import branch_service
from app.schemas import BranchCreate, BranchUpdate, StockTransferCreate

router = APIRouter()


@router.get("/api/branches")
def list_branches(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return branch_service.list_branches(db, current_user)


@router.post("/api/branches")
def create_branch(
    payload: BranchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return branch_service.create_branch(db, current_user, payload)


@router.get("/api/branches/{branch_id}/overview")
def branch_overview(
    branch_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Owner view of one branch: sales, stock, items below minimum, expiring units, staff on now."""
    return branch_service.branch_overview(db, branch_id)


@router.post("/api/branches/{branch_id}/eta-identity/release")
def release_eta_serial(branch_id: int, db: Session = Depends(get_db),
                       current_user: User = Depends(require_roles(["admin"]))):
    """Hand this branch's ETA device serial back, as an explicit action by the branch that holds it (#1727)."""
    return branch_service.release_eta_serial(db, current_user, branch_id)


@router.patch("/api/branches/{branch_id}")
def update_branch(
    branch_id: int,
    payload: BranchUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
    if_match: Optional[str] = Header(default=None),
):
    return branch_service.update_branch(db, current_user, branch_id, payload, if_match)


@router.delete("/api/branches/{branch_id}")
def delete_branch(
    branch_id: int,
    confirm: str = Query(""),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return branch_service.delete_branch(db, current_user, branch_id, confirm)


@router.get("/api/branches/transfers")
def list_transfers(
    limit: int = Query(default=40, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("transfers", ["admin", "inventory_manager", "pharmacist"])),
):
    return branch_service.list_transfers(db, current_user, limit, offset)


@router.post("/api/branches/transfers")
def create_stock_transfer(
    payload: StockTransferCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_page_roles("transfers", ["admin", "inventory_manager", "pharmacist"])),
):
    return branch_service.create_stock_transfer(db, current_user, payload)
