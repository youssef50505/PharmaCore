"""ETA e-receipt endpoints: readiness, status and receipt preview."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.database import get_db
from app.modules.finance.einvoice import ReceiptBuildError, build_sale_receipt, qr_content
from app.modules.finance.einvoice_config import load_config
from app.modules.finance.einvoice_serialization import to_wire_json
from app.modules.finance.einvoice_validation import validate_receipt
from app.models import Sale, SaleItem, User
from app.core.permissions import is_owner
from app.core.security import in_own_branch, require_roles
from app.shared.services import get_settings_dict

router = APIRouter()

EINVOICE_ROLES = ("admin", "pharmacist")
ETA_STATUS_BUCKETS = ("pending_config", "queued", "submitted", "failed")


def _resolve_branch(current_user: User, branch_id: Optional[int]) -> Optional[int]:
    if is_owner(current_user.role):
        return branch_id
    if not current_user.branch_id:
        raise HTTPException(status_code=403, detail="Your account is not linked to a branch.")
    if branch_id is not None and branch_id != current_user.branch_id:
        raise HTTPException(status_code=403, detail="You can only work in your own branch.")
    return current_user.branch_id


@router.get("/api/einvoice/status")
def get_einvoice_status(
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    eff_branch_id = _resolve_branch(current_user, branch_id)
    settings = get_settings_dict(db)
    cfg = load_config(settings)
    missing = cfg.missing_for_submission()

    counts = {k: 0 for k in ETA_STATUS_BUCKETS}
    q = db.query(Sale.eta_status, func.count(Sale.id))
    if eff_branch_id is not None:
        q = q.filter(Sale.branch_id == eff_branch_id)
    for raw_status, cnt in q.group_by(Sale.eta_status).all():
        key = (raw_status or "pending_config").strip() or "pending_config"
        if key not in counts:
            key = "pending_config"
        counts[key] += int(cnt or 0)

    return {
        "configured": not missing,
        "tax_id_set": len(cfg.rin) == 9,
        "environment": cfg.environment,
        "missing": missing,
        "counts": counts,
    }


@router.get("/api/einvoice/sales/{sale_id}/payload")
def get_sale_einvoice_payload(
    sale_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Preview of the ETA receipt for a sale. The real chain value (previousUUID) is set when it is queued."""
    sale = (
        db.query(Sale)
        .options(
            joinedload(Sale.items).joinedload(SaleItem.medicine),
            joinedload(Sale.branch),
            joinedload(Sale.customer),
        )
        .filter(Sale.id == sale_id)
        .first()
    )
    if not sale:
        raise HTTPException(status_code=404, detail="Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        raise HTTPException(status_code=403, detail="You can only work in your own branch.")

    settings = get_settings_dict(db)
    cfg = load_config(settings, sale.branch)
    eta_status = (sale.eta_status or "").strip() or "pending_config"
    base = {
        "sale_id": sale.id,
        "invoice_number": sale.invoice_number,
        "eta_status": eta_status,
        "preview": True,
    }
    try:
        doc = build_sale_receipt(sale, cfg, settings, previous_uuid="")
    except ReceiptBuildError as exc:
        return {**base, "ready": False, "problems": exc.problems, "eta_uuid": (sale.eta_uuid or "").strip(),
                "payload": None, "qr_content": "", "qr_tlv": ""}
    qr = qr_content(cfg, doc["header"]["uuid"], doc["header"]["dateTimeIssued"], Decimal(str(doc["totalAmount"])))
    return {
        **base,
        "ready": True,
        "problems": validate_receipt(doc),
        "eta_uuid": (sale.eta_uuid or "").strip() or doc["header"]["uuid"],
        "payload": json.loads(to_wire_json(doc)),
        "qr_content": qr,
        # The POS page renders this field as the receipt QR; it now carries the ETA portal link.
        "qr_tlv": qr,
    }
