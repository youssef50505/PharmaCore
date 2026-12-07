"""Settings reads and writes, below the settings router.

Moved verbatim from platform/api/settings_api.py so the router stays thin; behaviour is unchanged.
"""

from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.core.errors import ApiError
from app.core.permissions import ALL_PAGES, CAPABILITIES, ROLES, permissions_for
from app.core.security import log_audit
from app.models import Branch, Medicine, SystemSetting, User
from app.modules.finance.einvoice_config import BRANCH_KEYS
from app.modules.platform.settings_rules import VALIDATORS, audit_summary, validate_settings
from app.schemas import SettingsUpdate
from app.shared.services import get_settings_dict


def get_settings_view(db: Session) -> dict:
    rows = db.query(SystemSetting).all()
    return {r.key: r.value for r in rows if not r.key.startswith("alert_mute_user_")}


def tax_review_view(db: Session) -> dict:
    """The items nobody has given a VAT treatment: the count the settings screen shows, and the rows behind it so
    the owner can classify them one at a time. An item created without a choice is exempt by default, and this is
    where that default stops being invisible."""
    rows = (db.query(Medicine).filter(Medicine.tax_review_needed.is_(True)).order_by(Medicine.name_en).all())
    return {
        "count": len(rows),
        "items": [
            {"id": m.id, "name_en": m.name_en, "name_ar": m.name_ar,
             "tax_treatment": m.tax_treatment, "tax_reason_code": m.tax_reason_code}
            for m in rows
        ],
    }


def save_settings(payload: SettingsUpdate, db: Session, current_user: User) -> dict:
    incoming = dict(payload.settings)
    # `{eta_key}_{branch_id}` is how a branch states its own e-invoice identity; the reader has always looked for it
    # first, so the whitelist has to know the shape. Generated from einvoice_config.BRANCH_KEYS, and the branch has
    # to exist - `_999` is a typo, not a branch.
    per_branch = {}
    for key in list(incoming):
        base, _, suffix = key.rpartition("_")
        if base in BRANCH_KEYS and suffix.isdigit():
            if not db.query(Branch.id).filter(Branch.id == int(suffix)).first():
                raise ApiError(422, "settings_invalid", f"Invalid settings. {key}: branch {suffix} does not exist")
            per_branch[key] = (base, incoming.pop(key))
    clean, errors = validate_settings(incoming)
    for key, (base, value) in per_branch.items():
        try:
            clean[key] = VALIDATORS[base](str(value))
        except (ValueError, InvalidOperation) as exc:
            errors[key] = str(exc)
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
