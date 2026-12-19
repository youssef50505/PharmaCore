"""HTTP adapters for the catalogue's VAT treatment (#1683). Rules and persistence live in vat_treatment_service.

Owner only: a cashier classifies nothing, and the refusal is the endpoint's own, not a hidden button.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user, require_roles
from app.models import User
from app.modules.catalog import vat_treatment_service

router = APIRouter()
_OWNER_ROLES = ["admin"]


class VatTreatmentSet(BaseModel):
    treatment: str = Field(max_length=8)
    reason_code: str = Field(max_length=32)
    note: str = Field(default="", max_length=200)


@router.get("/api/catalog/vat-treatment")
def vat_treatment_review(
    days: int = Query(default=vat_treatment_service.DEFAULT_WINDOW_DAYS, ge=1, le=365),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_OWNER_ROLES)),
):
    """The items that look exempt and are still at the shop rate, the count left to classify, and the owner-manual
    figures the VAT report shows for the same window."""
    return vat_treatment_service.review(db, days=days, branch_id=branch_id)


@router.patch("/api/catalog/vat-treatment/{medicine_id}")
def vat_treatment_set(
    medicine_id: int,
    payload: VatTreatmentSet,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_OWNER_ROLES)),
):
    """Classify one item. Setting it back to the shop rate goes through here too."""
    return vat_treatment_service.set_treatment(db, current_user, medicine_id, payload.treatment,
                                               payload.reason_code, payload.note)
