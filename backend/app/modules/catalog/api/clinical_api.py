"""Clinical Intelligence, Smart Alternatives/Generics, and GS1 2D Barcode API routes."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.core.security import require_roles
from app.modules.catalog import clinical_service as svc
from app.modules.catalog.clinical_service import (  # noqa: F401  (kept importable from the router)
    _resolve_branch_id,
    _serialize_alternative,
)

router = APIRouter()

_CLINICAL_ROLES = ("admin", "pharmacist", "assistant")


class ClinicalCheckRequest(BaseModel):
    medicine_ids: list[int] = Field(default_factory=list, max_length=200)
    customer_id: Optional[int] = None


class ClinicalAckItem(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    rule_id: str = Field(default="", max_length=80)
    severity: str = Field(min_length=1, max_length=20)
    medicine_ids: list[int] = Field(default_factory=list, max_length=20)


class ClinicalAckRequest(BaseModel):
    alerts: list[ClinicalAckItem] = Field(min_length=1, max_length=50)
    context: str = Field(default="pos_sale", max_length=40)
    customer_id: Optional[int] = None
    sale_id: Optional[int] = None


@router.get("/api/clinical/alternatives/{medicine_id}")
def get_medicine_alternatives(
    medicine_id: int,
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    return svc.medicine_alternatives(db, medicine_id, branch_id, current_user)


@router.post("/api/clinical/check")
def check_clinical_safety(
    payload: ClinicalCheckRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    return svc.check_safety(db, payload, current_user)


@router.post("/api/clinical/acknowledge", status_code=201)
def acknowledge_clinical_alerts(
    payload: ClinicalAckRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    """The POS reports which clinical alerts the pharmacist saw and sold through: the audit trail for
    the day someone asks why an interaction was dispensed. This only records - it never blocks a sale."""
    return svc.acknowledge(db, payload, current_user)


@router.get("/api/clinical/dataset")
def get_clinical_dataset_info(
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    """Version, review status and cited sources of the clinical reference data."""
    return svc.dataset(current_user)


@router.get("/api/clinical/lasa/{medicine_id}")
def get_lasa_matches(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    """Active catalog medicines whose generic name is confusable with this medicine's (FDA/ISMP list)."""
    return svc.lasa_matches(db, medicine_id, current_user)


@router.get("/api/clinical/parse-gs1")
def parse_gs1_endpoint(
    code: str = Query(..., min_length=1),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    return svc.parse_gs1(db, code, branch_id, current_user)
