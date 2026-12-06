"""Settings reads and writes, below the settings router.

Moved verbatim from platform/api/settings_api.py so the router stays thin; behaviour is unchanged.
"""

from decimal import Decimal

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.permissions import ALL_PAGES, CAPABILITIES, ROLES, permissions_for
from app.core.security import log_audit
from app.models import SystemSetting, User
from app.modules.platform.settings_rules import audit_summary, validate_settings
from app.schemas import SettingsUpdate
from app.shared.services import get_settings_dict


def get_settings_view(db: Session) -> dict:
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows if not r.key.startswith("alert_mute_user_")}


def save_settings(payload: SettingsUpdate, db: Session, current_user: User) -> dict:
    stored = {k for (k,) in db.query(SystemSetting.key).all()}
    clean, errors = validate_settings(payload.settings, stored)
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


def role_matrix_view(db: Session) -> dict:
    settings = get_settings_dict(db)
    return {
        "pages": ALL_PAGES,
        "capabilities": list(CAPABILITIES),
        "roles": {role: permissions_for(role, settings) for role in ROLES},
    }
