"""ETA e-receipt queries and guards: readiness, queue status and the receipt preview behind the routes."""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Optional

from fastapi import Request
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.core.errors import ApiError
from app.modules.finance.einvoice import ReceiptBuildError, build_return_receipt, build_sale_receipt, qr_content
from app.models import EtaOutbox
from app.modules.finance.einvoice_config import PrimaryBranchUndetermined, load_config
from app.modules.finance.einvoice_queue import (
    previous_uuid_for,
    queue_summary,
    reissue,
    return_items_for,
    run_once,
    stored_receipt,
)
from app.modules.finance.einvoice_serialization import from_wire_json, to_wire_json
from app.modules.finance.einvoice_validation import validate_receipt
from app.models import Branch, Sale, SaleItem, User
from app.core.permissions import is_owner
from app.core.security import in_own_branch, log_denied
from app.shared.services import get_settings_dict

ETA_STATUS_BUCKETS = ("pending_config", "queued", "submitted", "valid", "failed")


def _resolve_branch(current_user: User, branch_id: Optional[int]) -> Optional[int]:
    if is_owner(current_user.role):
        return branch_id
    if not current_user.branch_id:
        raise ApiError(403, "branch_unlinked", "Your account is not linked to a branch.")
    if branch_id is not None and branch_id != current_user.branch_id:
        raise ApiError(403, "branch_forbidden", "You can only work in your own branch.")
    return current_user.branch_id


def einvoice_status(db: Session, branch_id: Optional[int], current_user: User) -> dict:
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


def list_queue(db: Session, status: Optional[str], limit: int, branch_id: Optional[int], current_user: User) -> dict:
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


def pending_config_sales(db: Session, page: int, page_size: int, branch_id: Optional[int],
                         current_user: User) -> dict:
    """The sales whose receipt has not been built yet because the shop is not configured to send.

    `list_queue` lists `EtaOutbox` rows, and a row is only written once a receipt is built - which cannot happen
    before the setup is done. So the queue is empty exactly while the most sales are waiting, and `einvoice_status`
    counted them on `Sale.eta_status` with nothing able to name them. This names them, read-only and paged: the
    count on the status screen and this total are the same predicate, so they cannot disagree.
    """
    eff_branch_id = _resolve_branch(current_user, branch_id)
    settled = [k for k in ETA_STATUS_BUCKETS if k != "pending_config"]
    # the same bucket the status counts: no value at all, an empty one, "pending_config", or a value outside the
    # known buckets (the status folds those into pending_config too)
    waiting = or_(Sale.eta_status.is_(None), ~func.trim(Sale.eta_status).in_(settled))
    q = db.query(Sale).filter(waiting)
    if eff_branch_id is not None:
        q = q.filter(Sale.branch_id == eff_branch_id)
    total = q.count()
    rows = (q.order_by(Sale.created_at.desc(), Sale.id.desc())
            .offset((page - 1) * page_size).limit(page_size).all())
    return {
        "items": [
            {
                "sale_id": r.id,
                "invoice_number": r.invoice_number,
                "sale_date": r.created_at.date().isoformat() if r.created_at else None,
                "total_amount": float(r.total_amount or 0),
            }
            for r in rows
        ],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def reissue_receipt(db: Session, outbox_id: int, request: Request, current_user: User) -> dict:
    """Re-issue an invalid receipt after the cause was fixed. The old row is kept as superseded."""
    _owner_only(current_user, request)
    try:
        row = reissue(db, outbox_id)
    except ReceiptBuildError as exc:
        raise ApiError(422, "einvoice_invalid", {"problems": exc.problems})
    except ValueError as exc:
        raise ApiError(409, "einvoice_conflict", str(exc))
    return {"id": row.id, "uuid": row.uuid, "status": row.status}


def run_now(db: Session, request: Request, current_user: User) -> dict:
    """Run one queue cycle right away (the background worker does the same on a timer)."""
    _owner_only(current_user, request)
    return run_once(db)


def _stored_eta(row, cfg) -> Optional[dict[str, str]]:
    """The identity of a receipt that is already in the outbox, read from the exact document ETA was given."""
    if row is None or not (row.payload or "").strip():
        return None
    try:
        doc = from_wire_json(row.payload)
    except (ValueError, KeyError):
        return None
    uuid = (row.uuid or doc["header"]["uuid"] or "").strip()
    if not uuid:
        return None
    return {"uuid": uuid, "qr": qr_content(cfg, uuid, doc["header"]["dateTimeIssued"], Decimal(str(doc["totalAmount"])))
            if cfg is not None else ""}


def _seller_address(cfg) -> str:
    """The seller's address exactly as the document sent to ETA carries it (#1781): street, building, city, governorate."""
    if cfg is None:
        return ""
    parts = [cfg.street, cfg.building_number, cfg.region_city, cfg.governorate]
    if (cfg.postal_code or "").strip():
        parts.append(cfg.postal_code)
    return ", ".join(str(p).strip() for p in parts if str(p or "").strip())


def _branch_ids(db: Session) -> list[int]:
    """Every branch id, so the primary-branch setting is checked against the branches that exist (#2025)."""
    return [row[0] for row in db.query(Branch.id).order_by(Branch.id).all()]


def _strip_eta_identity(eta: dict[str, str]) -> None:
    """Nothing on the paper may look like an e-receipt when the system is not sending one (#1780)."""
    for key in ("rin", "branch_code", "pos_serial", "uuid", "qr"):
        eta[key] = ""


def receipt_eta(sale, settings: dict[str, str], reference: str = "", with_qr: bool = True, db: Optional[Session] = None) -> dict[str, str]:
    """What a printed receipt carries besides its lines: seller identity, buyer identity, UUID and the QR.

    Built from the same config and the same document builder the screen uses, so the paper and the screen cannot
    disagree about the UUID, the RIN or the total. Never raises: a branch that has not registered with ETA still
    prints a receipt, and the page says the e-invoice was not submitted instead of losing the QR silently - the sale
    always completes, only the e-invoice is refused (the rule the till already follows).
    """
    branch = getattr(sale, "branch", None)
    undetermined = ""
    try:
        cfg = load_config(settings, branch, branch_ids=_branch_ids(db) if db is not None else None)
    except PrimaryBranchUndetermined as exc:
        # A named refusal, not "switched off": the pharmacy has to choose which branch owns the unsuffixed keys
        # before any receipt can carry an identity (#2025).
        cfg = None
        undetermined = exc.message
    except ValueError:
        cfg = None
    eta: dict[str, str] = {
        # the identity frozen on the sale wins over today's settings (#2025): a filed invoice cannot change
        "rin": (getattr(sale, "eta_tax_number", "") or (cfg.rin if cfg else "") or "").strip(),
        "seller_name": (settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en") or "").strip(),
        "seller_address": _seller_address(cfg),
        "branch_code": (getattr(sale, "eta_branch_code", "") or (cfg.branch_code if cfg else "") or "").strip(),
        "pos_serial": (getattr(sale, "eta_pos_serial", "") or (cfg.pos_serial if cfg else "") or "").strip(),
        "buyer_name": (getattr(sale, "customer_name", "") or "").strip(),
        "buyer_id": (getattr(sale, "buyer_national_id", "") or getattr(sale, "buyer_registration_number", "") or "").strip(),
        "payment": (getattr(sale, "payment_method", "") or "").upper(),
        "reference": (reference or "").strip(),
        "uuid": "",
        "qr": "",
        "state": "ok",
        "state_detail": "",
    }
    # The paper reflects what the system is doing, not what the settings say (#1780): off, not configured, and not
    # submitted yet are three different papers, and none of them may look like a submitted e-receipt.
    if cfg is None or not cfg.enabled:
        if undetermined:
            eta.update(state="missing", state_detail=undetermined)
        else:
            eta.update(state="disabled")
        _strip_eta_identity(eta)
        return eta
    missing = cfg.missing_for_submission()
    if missing:
        absent = ", ".join(missing)
        eta.update(state="missing", state_detail=absent)
        _strip_eta_identity(eta)
        return eta
    if not with_qr:
        return eta
    if db is not None:
        # A receipt already in the outbox has its identity decided: print exactly what ETA has, never a new hash.
        stored = _stored_eta(stored_receipt(db, sale_id=getattr(sale, "id", None)), cfg)
        if stored is not None:
            eta.update(stored)
            return eta
        # No row: the sale path could not queue it (or it is blocked). Print no UUID and no QR, and let the block say
        # the invoice was not submitted. A UUID we cannot stand behind is worse than an honest blank (#1772).
        eta.update(state="pending")
        return eta
    try:
        doc = build_sale_receipt(sale, cfg, settings, previous_uuid="")
    except (ReceiptBuildError, ValueError, KeyError):
        # the branch cannot issue an e-receipt for this sale; the paper still prints, with no QR and "not submitted"
        eta["uuid"] = (getattr(sale, "eta_uuid", "") or "").strip()
        return eta
    uuid = (getattr(sale, "eta_uuid", "") or doc["header"]["uuid"]).strip()
    eta["uuid"] = uuid
    eta["qr"] = qr_content(cfg, doc["header"]["uuid"], doc["header"]["dateTimeIssued"],
                           Decimal(str(doc["totalAmount"])))
    return eta


def return_receipt_eta(db: Session, ret, settings: dict[str, str]) -> Optional[dict[str, str]]:
    """A return receipt's own identity: its UUID and the QR built from that UUID (#1774).

    The return is a document of its own at ETA - it is submitted with a UUID of its own and a referenceUUID naming
    the sale receipt - so the paper has to carry that UUID. The seller and buyer lines stay the sale's: it is the
    same shop, the same customer and the same original invoice named on the paper.
    """
    sale = getattr(ret, "sale", None)
    if sale is None:
        return None
    eta = receipt_eta(sale, settings, reference=sale.invoice_number, with_qr=False)
    branch = getattr(ret, "branch", None) or getattr(sale, "branch", None)
    try:
        cfg = load_config(settings, branch, branch_ids=_branch_ids(db))
    except ValueError:
        return eta
    stored = _stored_eta(stored_receipt(db, return_id=getattr(ret, "id", None)), cfg)
    if stored is not None:
        eta.update(stored)
        return eta
    sale_row = stored_receipt(db, sale_id=sale.id)
    try:
        doc = build_return_receipt(
            ret, sale, cfg, settings,
            previous_uuid=previous_uuid_for(db, sale, cfg),
            reference_uuid=(sale_row.uuid if sale_row is not None else "") or "",
            reference_old_uuid=(getattr(sale_row, "reference_old_uuid", "") or "") if sale_row is not None else "",
            return_items=return_items_for(ret, sale),
            receipt_number=f"RET-{ret.id}",
        )
    except (ReceiptBuildError, ValueError, KeyError):
        return eta  # the paper still prints; the identity block says the return is not submitted yet
    uuid = doc["header"]["uuid"]
    eta["uuid"] = uuid
    eta["qr"] = qr_content(cfg, uuid, doc["header"]["dateTimeIssued"], Decimal(str(doc["totalAmount"])))
    return eta


def sale_payload(db: Session, sale_id: int, request: Request, current_user: User) -> dict:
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
    undetermined = ""
    try:
        cfg = load_config(settings, sale.branch, branch_ids=_branch_ids(db))
    except PrimaryBranchUndetermined as exc:
        cfg = None
        undetermined = exc.message
    eta_status = (sale.eta_status or "").strip() or "pending_config"
    # The identity the invoice was issued with (#2025): the till prints this, not today's settings. It is read from
    # the sale directly, because a missing ETA credential must not blank the seller's own identity on the slip.
    base = {
        "sale_id": sale.id,
        "invoice_number": sale.invoice_number,
        "eta_status": eta_status,
        "preview": True,
        "rin": (getattr(sale, "eta_tax_number", "") or (cfg.rin if cfg else "") or "").strip(),
        "branch_code": (getattr(sale, "eta_branch_code", "") or (cfg.branch_code if cfg else "") or "").strip(),
        "pos_serial": (getattr(sale, "eta_pos_serial", "") or (cfg.pos_serial if cfg else "") or "").strip(),
    }
    # What the till prints comes from here, so the screen answers the same question the paper does (#1780): a branch
    # whose sending is off, or whose credentials are incomplete, gets no QR to print - a code that resolves to
    # nothing on the portal is worse than a paper that says the invoice was not submitted.
    if undetermined:
        # The unsuffixed ETA keys have no owner: the screen says so by name instead of borrowing a branch (#2025).
        return {**base, "state": "missing", "state_detail": undetermined, "ready": False,
                "problems": [f"{PrimaryBranchUndetermined.code}: {undetermined}"],
                "eta_uuid": "", "payload": None, "qr_content": "", "qr_tlv": ""}
    if cfg is None or not cfg.enabled:
        # Still names what is missing: an owner who switches sending on later should learn from the screen what is
        # left to fill, but the state stays "switched off" so nothing prints as an e-receipt meanwhile.
        absent = cfg.missing_for_submission() if cfg is not None else []
        return {**base, "state": "disabled", "state_detail": "", "ready": False,
                "problems": [f"missing setting: {m}" for m in absent],
                "eta_uuid": "", "payload": None, "qr_content": "", "qr_tlv": ""}
    missing = cfg.missing_for_submission()
    if missing:
        return {**base, "state": "missing", "state_detail": ", ".join(missing), "ready": False,
                "problems": [f"missing setting: {m}" for m in missing],
                "eta_uuid": "", "payload": None, "qr_content": "", "qr_tlv": ""}
    try:
        doc = build_sale_receipt(sale, cfg, settings, previous_uuid=previous_uuid_for(db, sale, cfg))
    except ReceiptBuildError as exc:
        return {**base, "state": "missing", "state_detail": ", ".join(exc.problems) or "settings",
                "ready": False, "problems": exc.problems, "eta_uuid": (sale.eta_uuid or "").strip(),
                "payload": None, "qr_content": "", "qr_tlv": ""}
    qr = qr_content(cfg, doc["header"]["uuid"], doc["header"]["dateTimeIssued"], Decimal(str(doc["totalAmount"])))
    # A receipt that is not in the outbox yet has no UUID ETA will ever know: the paper prints the notice instead of
    # a QR for a document nobody sent (#1772). Only a queued or accepted row may put a code on the paper.
    stored = _stored_eta(stored_receipt(db, sale_id=sale.id), cfg)
    if stored is None:
        return {**base, "state": "pending", "state_detail": "", "ready": True,
                "problems": validate_receipt(doc), "eta_uuid": "",
                "payload": json.loads(to_wire_json(doc)), "qr_content": "", "qr_tlv": ""}
    return {
        **base,
        "state": "ok",
        "state_detail": "",
        "ready": True,
        "problems": validate_receipt(doc),
        "eta_uuid": stored["uuid"],
        "payload": json.loads(to_wire_json(doc)),
        "qr_content": stored["qr"],
        # The POS page renders this field as the receipt QR; it carries the UUID the outbox actually holds.
        "qr_tlv": stored["qr"],
    }
