"""System settings and the role matrix."""

from decimal import Decimal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.database import get_db
from app.models import SystemSetting, User
from app.core.permissions import ALL_PAGES, CAPABILITIES, ROLES, permissions_for
from app.schemas import SettingsUpdate
from app.core.security import get_current_user, log_audit, require_roles
from app.shared.services import get_settings_dict
from app.modules.platform.settings_rules import audit_summary, validate_settings

router = APIRouter()


@router.get("/api/settings")
def get_settings(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows if not r.key.startswith("alert_mute_user_")}


@router.put("/api/settings")
def update_settings(
    payload: SettingsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    clean, errors = validate_settings(payload.settings)
    if errors:
        detail = "; ".join(f"{k}: {msg}" for k, msg in errors.items())
        raise ApiError(422, "settings_invalid", f"Invalid settings. {detail}")
    if "payroll_insurance_floor" in clean or "payroll_insurance_ceiling" in clean:
        # a floor above a non-zero ceiling is a typo: the ceiling would silently win and under-deduct
        saved = {r.key: r.value for r in db.query(SystemSetting).filter(
            SystemSetting.key.in_(["payroll_insurance_floor", "payroll_insurance_ceiling"])).all()}
        floor = Decimal(clean.get("payroll_insurance_floor", saved.get("payroll_insurance_floor") or "0") or "0")
        ceiling = Decimal(clean.get("payroll_insurance_ceiling", saved.get("payroll_insurance_ceiling") or "0") or "0")
        if ceiling > 0 and floor > ceiling:
            detail = "payroll_insurance_floor: cannot be above the ceiling"
            raise ApiError(422, "settings_invalid", f"Invalid settings. {detail}")  # same shape as above: the generic Arabic prefix applies
    old = {r.key: r.value for r in db.query(SystemSetting).filter(SystemSetting.key.in_(list(clean.keys()))).all()}
    for k, v in clean.items():
        row = db.query(SystemSetting).filter(SystemSetting.key == k).first()
        if row:
            row.value = v
        else:
            db.add(SystemSetting(key=k, value=v))
    log_audit(db, "SETTINGS_UPDATED", "settings", details=audit_summary(old, clean)[:480], user=current_user)
    db.commit()
    return {"status": "updated"}


@router.get("/api/security/role-matrix")
def role_matrix(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin"])),
):
    """Read-only matrix of every role's pages and capabilities (drives the Settings view). Admin only."""
    settings = get_settings_dict(db)
    return {
        "pages": ALL_PAGES,
        "capabilities": list(CAPABILITIES),
        "roles": {role: permissions_for(role, settings) for role in ROLES},
    }
