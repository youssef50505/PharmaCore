from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import User
from ..security import require_roles
from ..system_status import build_status

router = APIRouter()


@router.get("/api/admin/system-status")
def system_status(db: Session = Depends(get_db), current_user: User = Depends(require_roles(["admin"]))):
    """Owner-only health numbers for the System Health panel."""
    return build_status(db)
