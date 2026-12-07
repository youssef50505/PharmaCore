"""System settings and the role matrix."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.core.security import get_current_user, require_roles
from app.schemas import SettingsUpdate
from app.modules.platform.settings_service import (get_settings_view, role_matrix_view, save_settings,
                                                   tax_review_view)

router = APIRouter()


@router.get("/api/settings")
def get_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return get_settings_view(db)


@router.get("/api/settings/tax-review")
def tax_review(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return tax_review_view(db)


@router.put("/api/settings")
def update_settings(
    payload: SettingsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    return save_settings(payload, db, current_user)


@router.get("/api/security/role-matrix")
def role_matrix(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Read-only matrix of every role's pages and capabilities (drives the Settings view). Admin only."""
    return role_matrix_view(db)
