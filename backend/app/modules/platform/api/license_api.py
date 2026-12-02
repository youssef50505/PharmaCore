from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.security import get_current_user, log_audit, require_roles
from app.models import User
from app.modules.platform import license_service as svc
from app.modules.platform.licensing import LicenseError

router = APIRouter()


class ActivateIn(BaseModel):
    license: str = Field(min_length=2, max_length=20000, description="The full text of the .license file")


@router.get("/api/license/status")
def license_status(current_user: User = Depends(get_current_user)):
    """Any signed-in user (the banner shows to everyone). Customer name, expiry and this computer's machine code:
    not public, so it needs a session like the rest of the API."""
    return svc.get_status().as_dict()


@router.post("/api/license/activate")
def activate_license(body: ActivateIn, db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only: installs a license file after checking signature, machine and expiry. Works while the app is
    read-only because /api/license/ is exempt from the read-only rule."""
    try:
        status = svc.install_license(body.license)
    except LicenseError as exc:
        raise ApiError(422, "license_rejected", str(exc))
    log_audit(db, "LICENSE_ACTIVATED", "system", status.license_id,
              f"license {status.license_id} for {status.customer}, expires {status.expires_at or 'never'}", user=current_user)
    db.commit()
    return status.as_dict()
