"""ETA e-receipt queries and guards: readiness, queue status and the receipt preview behind the routes."""
from __future__ import annotations

import logging

import json
from decimal import Decimal
from typing import Optional

from fastapi import Request
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.errors import ApiError
from app.modules.finance.einvoice import ReceiptBuildError, build_return_receipt, build_sale_receipt, qr_content
from app.models import EtaOutbox
from app.modules.finance.einvoice_config import load_config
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
from app.models import Sale, SaleItem, User
from app.core.permissions import is_owner
from app.core.security import in_own_branch, log_denied
from app.shared.pdf import receipt_qr_caption
from app.shared.services import get_settings_dict

ETA_STATUS_BUCKETS = ("pending_config", "queued", "submitted", "valid", "failed")


logger = logging.getLogger(__name__)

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


def _seller_name(settings: dict[str, str], lang: str = "en") -> str:
    """The pharmacy's name on a paper in this language: its trade name, then its legal name, in that language."""
    if str(lang or "").strip().lower() == "ar":
        keys = ("pharmacy_trade_name", "pharmacy_trade_name_ar", "trade_name",
                "pharmacy_name_ar", "pharmacy_name_en")
    else:
        keys = ("pharmacy_trade_name_en", "pharmacy_name_en", "pharmacy_trade_name", "trade_name",
                "pharmacy_name_ar")
    for key in keys:
        value = (settings.get(key) or "").strip()
        if value:
            return value
    return ""


def _strip_eta_identity(eta: dict[str, str]) -> None:
    """Nothing on the paper may look like a *submitted* e-receipt when the system is not sending one (#1780).

    That is the UUID and the QR code - the two things only a submitted e-receipt has. The pharmacy's own registration
    number, branch code and till serial are not e-receipt artefacts: they are who issued the paper, and a receipt that
    hides them because the submission is off leaves the customer holding an anonymous page (P1 on the paper).
    """
    for key in ("uuid", "qr"):
        eta[key] = ""


def receipt_eta(sale, settings: dict[str, str], reference: str = "", with_qr: bool = True, db: Optional[Session] = None,
                lang: str = "en") -> dict[str, str]:
    """What a printed receipt carries besides its lines: seller identity, buyer identity, UUID and the QR.

    Built from the same config and the same document builder the screen uses, so the paper and the screen cannot
    disagree about the UUID, the RIN or the total. Never raises: a branch that has not registered with ETA still
    prints a receipt, and the page says the e-invoice was not submitted instead of losing the QR silently - the sale
    always completes, only the e-invoice is refused (the rule the till already follows).
    """
    branch = getattr(sale, "branch", None)
    try:
        cfg = load_config(settings, branch)
    except ValueError:
        cfg = None
    eta: dict[str, str] = {
        "rin": (cfg.rin if cfg else "") or "",
        # The customer knows the shop by its trade name; the legal name is the fallback, not the other way round. The
        # name follows the paper's language too: an English receipt that opens with the Arabic name tells an English
        # reader nothing, and the settings' own English name is not an invention (#1828).
        "seller_name": _seller_name(settings, lang).strip(),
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
        # The paper says what actually happened to the document, in three different papers (#1837): the identity is
        # printed only for a receipt ETA has. A row still in the outbox is "waiting to be sent", a blocked or failed
        # row is "not sent" with the reason, and no row at all is "not known" - never "sent". A queued receipt is not
        # a receipt the tax authority holds, and a UUID on the customer's paper says that it is.
        row = stored_receipt(db, sale_id=getattr(sale, "id", None))
        status = (getattr(row, "status", "") or "").strip().lower()
        if row is not None and status in ("submitted", "valid"):
            # A receipt already in the outbox has its identity decided: print exactly what ETA has, never a new hash.
            stored = _stored_eta(row, cfg)
            if stored is not None:
                eta.update(stored)
                return eta
        if row is not None and status in ("blocked", "failed"):
            eta.update(state="blocked", state_detail=(getattr(row, "last_error", "") or "").strip())
            return eta
        if row is not None:
            eta.update(state="queued")
            return eta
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
        cfg = load_config(settings, branch)
    except ValueError:
        return eta
    row = stored_receipt(db, return_id=getattr(ret, "id", None))
    status = (getattr(row, "status", "") or "").strip().lower()
    # The paper says what actually happened to the document, in three different papers (#1837): the identity is printed
    # only for a return ETA has. A row that is still in the outbox is "waiting to be sent", a blocked or failed row is
    # "not sent" with the reason, and no row at all is "not known" - never "sent". Absence of a row is not evidence of
    # submission, and the old code read it as if the document existed because it could be rebuilt.
    if row is not None and status in ("submitted", "valid"):
        stored = _stored_eta(row, cfg)
        if stored is not None:
            eta.update(stored)
            return eta
    if row is not None and status in ("blocked", "failed"):
        eta.update(state="blocked", state_detail=(getattr(row, "last_error", "") or "").strip())
        logger.info("ETA: return %s is %s - the voucher prints no UUID or QR (#1837)", getattr(ret, "id", "?"), status)
        return eta
    if row is not None:
        eta.update(state="queued")
        logger.info("ETA: return %s is queued and not sent yet - the voucher prints no UUID or QR (#1837)",
                    getattr(ret, "id", "?"))
        return eta
    eta.update(state="pending")
    logger.info("ETA: return %s has no outbox row at all - the voucher prints no UUID or QR (#1772, #1837)",
                getattr(ret, "id", "?"))
    return eta


def return_payload(db: Session, return_id: int, current_user: User) -> dict:
    """What the till prints on a return voucher: the return's own UUID, its QR, the seller identity and the caption.

    A return is its own document at ETA (#1774), so the paper the customer is handed has to carry the return's UUID
    and not the sale's. The sale payload answers the same shape for a sale, and both read the UUID, the QR and the
    caption from the one place that builds the document the PDF prints (#1827).
    """
    from app.models.sales_pos import SaleReturn

    ret = (db.query(SaleReturn)
           .options(joinedload(SaleReturn.sale), joinedload(SaleReturn.items))
           .filter(SaleReturn.id == return_id).first())
    if ret is None:
        raise ApiError(404, "return_not_found", "Return not found.")
    if not in_own_branch(current_user, ret.branch_id):
        raise ApiError(404, "return_not_found", "Return not found.")
    settings = get_settings_dict(db)
    eta = return_receipt_eta(db, ret, settings) or {}
    branch = getattr(ret, "branch", None) or getattr(ret.sale, "branch", None) if ret.sale else None
    try:
        cfg = load_config(settings, branch)
    except ValueError:
        cfg = None
    state = str(eta.get("state", "") or "ok").strip().lower()
    return {
        "return_id": ret.id,
        "return_number": f"RET-{ret.id:05d}",
        "invoice_number": ret.sale.invoice_number if ret.sale else "",
        "eta_status": (getattr(ret, "eta_status", "") or "").strip(),
        "state": state,
        "state_detail": str(eta.get("state_detail", "") or ""),
        "eta_uuid": str(eta.get("uuid", "") or ""),
        # the POS page renders this as the voucher QR; it is the same string the PDF draws
        "qr_tlv": str(eta.get("qr", "") or "") if state in ("", "ok") else "",
        "identity": _slip_identity(cfg, settings) if cfg is not None else None,
        "caption_ar": receipt_qr_caption("ar"),
        "caption_en": receipt_qr_caption("en"),
    }


def _slip_identity(cfg, settings: dict) -> dict:
    """The seller block a printed e-receipt carries (Law 206/2020 art. 37, exec regs art. 42): who sold it, where,
    under which registration and from which till. The address is the same one the document sent to ETA carries, in the
    same order (#1781) - the slip and the PDF must not describe the shop differently. The UUID and the QR are not here:
    those belong to the ETA notice block (#1780)."""
    address = ", ".join(
        str(part).strip()
        for part in (cfg.street, cfg.building_number, cfg.region_city, cfg.governorate, cfg.postal_code)
        if str(part or "").strip()
    )
    return {
        "seller_name": settings.get("pharmacy_name_ar") or settings.get("pharmacy_name_en") or "",
        "seller_name_en": settings.get("pharmacy_name_en") or "",
        "address": address,
        "rin": cfg.rin,
        "branch_code": cfg.branch_code,
        "pos_serial": cfg.pos_serial,
    }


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
    cfg = load_config(settings, sale.branch)
    eta_status = (sale.eta_status or "").strip() or "pending_config"
    base = {
        "sale_id": sale.id,
        "invoice_number": sale.invoice_number,
        "eta_status": eta_status,
        "preview": True,
    }
    # What the till prints comes from here, so the screen answers the same question the paper does (#1780): a branch
    # whose sending is off, or whose credentials are incomplete, gets no QR to print - a code that resolves to
    # nothing on the portal is worse than a paper that says the invoice was not submitted.
    if cfg is None or not cfg.enabled:
        # Still names what is missing: an owner who switches sending on later should learn from the screen what is
        # left to fill, but the state stays "switched off" so nothing prints as an e-receipt meanwhile.
        absent = cfg.missing_for_submission() if cfg is not None else []
        return {**base, "state": "disabled", "state_detail": "", "ready": False,
                "problems": [f"missing setting: {m}" for m in absent],
                "eta_uuid": "", "payload": None, "qr_content": "", "qr_tlv": "", "identity": None}
    missing = cfg.missing_for_submission()
    if missing:
        return {**base, "state": "missing", "state_detail": ", ".join(missing), "ready": False,
                "problems": [f"missing setting: {m}" for m in missing],
                "eta_uuid": "", "payload": None, "qr_content": "", "qr_tlv": "", "identity": None}
    try:
        doc = build_sale_receipt(sale, cfg, settings, previous_uuid=previous_uuid_for(db, sale, cfg))
    except ReceiptBuildError as exc:
        return {**base, "state": "missing", "state_detail": ", ".join(exc.problems) or "settings",
                "ready": False, "problems": exc.problems, "eta_uuid": (sale.eta_uuid or "").strip(),
                "payload": None, "qr_content": "", "qr_tlv": "", "identity": None}
    # The slip says what actually happened to the document (#1837), the same three papers the voucher prints: only a
    # receipt ETA has carries the UUID and the QR. A queued receipt is not one ETA holds, and a code on the customer's
    # paper says that it is. The invoice number and the seller block print in every state, so the paper is still
    # findable at the counter and still names the shop (#1773).
    common = {
        **base,
        "ready": True,
        "problems": validate_receipt(doc),
        "payload": json.loads(to_wire_json(doc)),
        # the words under the QR: the slip, the voucher and the PDF print this one string (#1826/#1827)
        "caption_ar": receipt_qr_caption("ar"),
        "caption_en": receipt_qr_caption("en"),
    }
    row = stored_receipt(db, sale_id=sale.id)
    status = (getattr(row, "status", "") or "").strip().lower()
    if row is not None and status in ("submitted", "valid"):
        stored = _stored_eta(row, cfg)
        if stored is not None:
            return {**common, "state": "ok", "state_detail": "", "eta_uuid": stored["uuid"],
                    # The POS page renders this field as the receipt QR; it carries the UUID ETA actually holds.
                    "qr_content": stored["qr"], "qr_tlv": stored["qr"],
                    # the seller block the till prints under the totals (#1773): an accepted e-receipt names its issuer
                    "identity": _slip_identity(cfg, settings)}
    # the seller block is the shop's own identity, not the receipt's (#1773): it prints whenever the document exists,
    # and the two things only a submitted e-receipt has - the UUID and the QR - are what the state withholds
    if row is not None and status in ("blocked", "failed"):
        return {**common, "state": "blocked", "state_detail": (getattr(row, "last_error", "") or "").strip(),
                "eta_uuid": "", "qr_content": "", "qr_tlv": "", "identity": _slip_identity(cfg, settings)}
    if row is not None:
        return {**common, "state": "queued", "state_detail": "", "eta_uuid": "", "qr_content": "", "qr_tlv": "",
                "identity": _slip_identity(cfg, settings)}
    return {**common, "state": "pending", "state_detail": "", "eta_uuid": "", "qr_content": "", "qr_tlv": "",
            "identity": None}
