from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models import User
from app.modules.platform import license_service as svc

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
    return svc.activate(db, body.license, current_user)
