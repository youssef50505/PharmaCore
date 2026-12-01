"""Batch recall routes: the logic lives in `app.modules.inventory.recall_service`."""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.access import require_page_roles
from app.core.database import get_db
from app.models import User
from app.modules.inventory import recall_service as svc
from app.schemas import RecallClose, RecallCreate
from app.shared.pagination import MAX_LIMIT

router = APIRouter()
_ROLES = ["admin", "pharmacist", "inventory_manager"]


@router.post("/api/recalls")
def open_recall(payload: RecallCreate, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("recalls", _ROLES))):
    return svc.create_recall(db, current_user, payload)


@router.get("/api/recalls")
def list_recalls(status: str = Query(default="", pattern="^(|open|closed)$"), limit: int = Query(default=100, ge=1, le=MAX_LIMIT),
                 offset: int = Query(default=0, ge=0), db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("recalls", _ROLES))):
    return svc.list_recalls(db, status, limit, offset)


@router.get("/api/recalls/{recall_id}")
def recall_detail(recall_id: int, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("recalls", _ROLES))):
    return svc.recall_detail(db, current_user, recall_id)


@router.post("/api/recalls/{recall_id}/close")
def close_recall(recall_id: int, payload: RecallClose, db: Session = Depends(get_db), current_user: User = Depends(require_page_roles("recalls", _ROLES))):
    return svc.close_recall(db, current_user, recall_id, payload.action)
