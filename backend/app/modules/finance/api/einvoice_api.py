"""ETA e-receipt endpoints: readiness, status and receipt preview."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.errors import ApiError
from app.core.database import get_db
from app.modules.finance.einvoice import ReceiptBuildError, build_sale_receipt, qr_content
from app.models import EtaOutbox
from app.modules.finance.einvoice_config import load_config
from app.modules.finance.einvoice_queue import queue_summary, reissue, run_once
from app.modules.finance.einvoice_serialization import to_wire_json
from app.modules.finance.einvoice_validation import validate_receipt
from app.models import Sale, SaleItem, User
from app.core.permissions import is_owner
from app.core.security import in_own_branch, log_denied, require_roles
from app.shared.services import get_settings_dict

router = APIRouter()

EINVOICE_ROLES = ("admin", "pharmacist")
ETA_STATUS_BUCKETS = ("pending_config", "queued", "submitted", "valid", "failed")


def _resolve_branch(current_user: User, branch_id: Optional[int]) -> Optional[int]:
    if is_owner(current_user.role):
        return branch_id
    if not current_user.branch_id:
        raise ApiError(403, "branch_unlinked", "Your account is not linked to a branch.")
    if branch_id is not None and branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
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
        "enabled": cfg.enabled,
        "start_at": (settings.get("eta_start_at") or "").strip(),
        "signing": "configured" if cfg.signer_command.strip() else "not configured",
        "queue": queue_summary(db, eff_branch_id),
    }


def _owner_only(current_user: User, request: Request) -> None:
    if not is_owner(current_user.role):
        # Owner-only money operations: the refusal is audited like every other permission deny.
        log_denied(current_user, request, "owner")
        raise ApiError(403, "owner_only", "Only the owner can do this.")


@router.get("/api/einvoice/queue")
def list_queue(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    eff_branch_id = _resolve_branch(current_user, branch_id)
    q = db.query(EtaOutbox)
    if eff_branch_id is not None:
        q = q.filter(EtaOutbox.branch_id == eff_branch_id)
    if status:
        q = q.filter(EtaOutbox.status == status)
    rows = q.order_by(EtaOutbox.id.desc()).limit(limit).all()
    return {
        "items": [
            {
                "id": r.id, "kind": r.doc_kind, "sale_id": r.sale_id, "return_id": r.return_id,
                "receipt_number": r.receipt_number, "uuid": r.uuid, "status": r.status,
                "attempts": r.attempts, "next_attempt_at": r.next_attempt_at.isoformat() if r.next_attempt_at else None,
                "last_error": r.last_error, "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.post("/api/einvoice/queue/{outbox_id}/reissue")
def reissue_receipt(
    outbox_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Re-issue an invalid receipt after the cause was fixed. The old row is kept as superseded."""
    _owner_only(current_user, request)
    try:
        row = reissue(db, outbox_id)
    except ReceiptBuildError as exc:
        raise ApiError(422, "einvoice_invalid", {"problems": exc.problems})
    except ValueError as exc:
        raise ApiError(409, "einvoice_conflict", str(exc))
    return {"id": row.id, "uuid": row.uuid, "status": row.status}


@router.post("/api/einvoice/run-now")
def run_now(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(EINVOICE_ROLES)),
):
    """Run one queue cycle right away (the background worker does the same on a timer)."""
    _owner_only(current_user, request)
    return run_once(db)


@router.get("/api/einvoice/sales/{sale_id}/payload")
def get_sale_einvoice_payload(
    sale_id: int,
    request: Request,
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
        raise ApiError(404, "sale_not_found", "Sale not found.")
    if not in_own_branch(current_user, sale.branch_id):
        log_denied(current_user, request, "own branch")
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")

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
