"""ETA e-receipt outbox: queue receipts, send them in batches, retry, read ETA's verdict.

Flow
  ingest()          sales and returns since `eta_start_at` that have no outbox row become receipts
  process_due()     queued receipts are signed (if a signer is set) and sent in batches
  poll_submitted()  ETA validates after accepting; this reads the verdict (valid / invalid)
  reissue()         an invalid or blocked receipt is rebuilt with a new UUID and referenceOldUUID

Chain: every receipt carries the UUID of the previous receipt of the same POS. The chain value moves only
when a receipt is queued (inside one transaction), so no two receipts can share a predecessor.

Time limit: ETA wants a receipt within 24 hours of issue (https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/).
`at_risk` counts receipts that are still not sent after AT_RISK_HOURS.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Optional

from sqlalchemy.orm import Session, joinedload

from app.core import clock
from app.models import Branch, EtaOutbox, EtaPosChain, Sale, SaleItem, SaleReturn, SaleReturnItem
from app.modules.finance import einvoice_codes as codes
from app.modules.finance.einvoice import (
    ReceiptBuildError,
    build_return_receipt,
    build_sale_receipt,
)
from app.modules.finance.einvoice_client import (
    EtaAuthError,
    EtaClient,
    EtaRejectedError,
    EtaRetryableError,
)
from app.modules.finance.einvoice_config import EtaConfig, PrimaryBranchUndetermined, load_config
from app.modules.finance.einvoice_serialization import batch_hash, from_wire_json, to_wire_json
from app.modules.finance.einvoice_signing import Signer, SigningError
from app.modules.finance.einvoice_validation import validate_receipt
from app.shared.services import D, allocate_money, money_round

log = logging.getLogger("pharmacore.eta")

STUCK_ATTEMPTS = 10    # tried this many times and still unsent: the owner has to see it
STUCK_ROWS_LIMIT = 50  # how many of them the screen lists, next to the count

AT_RISK_HOURS = 20
BACKOFF_SECONDS = (60, 300, 900, 3600, 3600 * 3)
CLAIM_SECONDS = 900  # how long a cycle owns the rows it took, before another cycle may take them again
CHAIN_LOCK = threading.Lock()
LIVE_STATUSES = ("blocked", "queued", "submitted", "invalid")
ERROR_TEXT_LIMIT = 2000


def _backoff(attempts: int) -> int:
    return BACKOFF_SECONDS[min(max(attempts, 1), len(BACKOFF_SECONDS)) - 1]


def _sale_status(row_status: str) -> str:
    return {"queued": "queued", "submitted": "submitted", "valid": "valid"}.get(row_status, "failed")


def _set_sale_status(db: Session, row: EtaOutbox) -> None:
    if row.sale_id and row.doc_kind == "sale":
        sale = db.get(Sale, row.sale_id)
        if sale is not None:
            sale.eta_status = _sale_status(row.status)
            if row.uuid:
                sale.eta_uuid = row.uuid


def parse_start(settings: dict[str, str]) -> Optional[datetime]:
    raw = (settings.get("eta_start_at") or "").strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


# --- chain -----------------------------------------------------------------
def _chain_for_update(db: Session, pos_serial: str) -> EtaPosChain:
    chain = db.query(EtaPosChain).filter(EtaPosChain.pos_serial == pos_serial).with_for_update().first()
    if chain is None:
        chain = EtaPosChain(pos_serial=pos_serial, last_uuid="")
        db.add(chain)
        db.flush()
    return chain


def _store(
    db: Session,
    *,
    cfg: EtaConfig,
    branch_id: int,
    kind: str,
    sale_id: Optional[int],
    return_id: Optional[int],
    receipt_number: str,
    build,
    now: datetime,
) -> EtaOutbox:
    """Build with the current chain value, validate, and store. A receipt that cannot be built is stored as blocked."""
    with CHAIN_LOCK:
        chain = _chain_for_update(db, cfg.pos_serial) if cfg.pos_serial else None
        previous = chain.last_uuid if chain else ""
        problems: list[str] = []
        doc = None
        try:
            doc = build(previous)
            problems = validate_receipt(doc)
        except ReceiptBuildError as exc:
            problems = exc.problems
        row = EtaOutbox(
            branch_id=branch_id,
            doc_kind=kind,
            sale_id=sale_id,
            return_id=return_id,
            pos_serial=cfg.pos_serial,
            receipt_number=receipt_number,
            created_at=now,
            updated_at=now,
        )
        if doc is not None and not problems and chain is not None:
            row.uuid = doc["header"]["uuid"]
            row.previous_uuid = previous
            row.reference_old_uuid = doc["header"].get("referenceOldUUID", "")
            row.payload = to_wire_json(doc)
            row.total_amount = float(doc["totalAmount"])
            row.status = "queued"
            row.next_attempt_at = now
            chain.last_uuid = row.uuid
        else:
            row.status = "blocked"
            row.last_error = "; ".join(problems)[:ERROR_TEXT_LIMIT]
        db.add(row)
        db.flush()
        _set_sale_status(db, row)
        db.commit()
        return row


# --- ingest ----------------------------------------------------------------
def _full_refund_rows(sale: Sale) -> list[Any]:
    """A whole-invoice refund has no SaleReturn rows: return every line for what the customer paid for it."""
    items = list(sale.items)
    amounts = allocate_money(money_round(D(sale.total_amount)), [money_round(D(i.line_total)) for i in items])
    return [
        SimpleNamespace(
            id=i.id, medicine_id=i.medicine_id, medicine=i.medicine, unit=i.unit, unit_price=i.unit_price,
            quantity=i.quantity, amount=a, sale_item=i,
        )
        for i, a in zip(items, amounts)
    ]


def stored_receipt(db: Session, sale_id: Optional[int] = None, return_id: Optional[int] = None) -> Optional[EtaOutbox]:
    """The outbox row for a sale or a return, newest first: what ETA will receive, or what it already has."""
    q = db.query(EtaOutbox)
    if return_id is not None:
        q = q.filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id == return_id)
    elif sale_id is not None:
        q = q.filter(EtaOutbox.doc_kind == "sale", EtaOutbox.sale_id == sale_id)
    return q.order_by(EtaOutbox.id.desc()).first()


def previous_uuid_for(db: Session, sale, cfg=None) -> str:
    """The chain value the outbox will build this sale's receipt with, so the paper prints the UUID ETA will receive.

    The UUID is the hash of the whole document, previousUUID included. Building the paper with an empty chain value
    gave the first receipt of a POS the right UUID and every later one a UUID that exists nowhere: the customer walks
    out with a QR that points at a receipt the tax authority never got (#1772).
    """
    row = stored_receipt(db, sale_id=getattr(sale, "id", None))
    if row is not None:
        return row.previous_uuid or ""
    serial = (getattr(sale, "eta_pos_serial", "") or (cfg.pos_serial if cfg is not None else "") or "").strip()
    if not serial:
        return ""
    chain = db.query(EtaPosChain).filter(EtaPosChain.pos_serial == serial).first()
    return (chain.last_uuid if chain is not None else "") or ""


def enqueue_sale_receipt(db: Session, sale, now: Optional[datetime] = None) -> Optional[EtaOutbox]:
    """Queue one sale's receipt right away, with the chain value it will be sent with.

    The receipt's UUID is the hash of a document that carries the POS chain, so it cannot be known before the row
    exists. Deciding it here, when the sale is made, is what lets the paper the customer takes home print the UUID
    ETA will receive (#1772) instead of one that changes a minute later.
    """
    from app.shared.services import get_settings_dict

    now = now or clock.now()
    settings = get_settings_dict(db)
    try:
        cfg = load_config(settings, getattr(sale, "branch", None), branch_ids=_branch_ids(db))
    except PrimaryBranchUndetermined as exc:
        # No identity to send under: the receipt is blocked with the reason, not queued as branch 1's (#2025).
        existing = stored_receipt(db, sale_id=sale.id)
        if existing is not None:
            return existing
        return _store_blocked_sale(db, sale, exc.message, now)
    start = parse_start(settings)
    if not cfg.enabled or start is None:
        return None
    if getattr(sale, "created_at", None) is not None and sale.created_at < start:
        return None  # a sale from before eta_start_at is never sent by accident
    existing = stored_receipt(db, sale_id=sale.id)
    if existing is not None:
        return existing
    return _store(
        db, cfg=cfg, branch_id=sale.branch_id, kind="sale", sale_id=sale.id, return_id=None,
        receipt_number=sale.invoice_number,
        build=lambda prev, s=sale, c=cfg: build_sale_receipt(s, c, settings, prev),
        now=now,
    )


def enqueue_sale_receipt_quietly(db: Session, sale, now: Optional[datetime] = None) -> None:
    """The same, for the sale path: a receipt that cannot be queued must never fail the sale.

    The sale is already committed when this runs. Whatever goes wrong - settings, a build the branch cannot issue, a
    database error - is logged and rolled back, and the paper then prints no QR and says the invoice was not
    submitted: a wrong UUID on the customer's paper is worse than a paper that admits it (#1772).
    """
    try:
        enqueue_sale_receipt(db, sale, now)
    except Exception:  # noqa: BLE001 - the sale already happened; nothing here may undo or block it
        db.rollback()
        log.warning("ETA: the receipt for sale %s was not queued at sale time", getattr(sale, "id", "?"), exc_info=True)


def return_items_for(ret, sale) -> Optional[list]:
    """The lines the return receipt is built from: the return's own items, or every line for a whole-invoice refund."""
    items = list(getattr(ret, "items", None) or [])
    if items:
        return None  # the builder reads them from the return itself
    return _full_refund_rows(sale) if sale is not None else None


def _sale_receipt_uuid(db: Session, sale_id: int) -> str:
    row = (
        db.query(EtaOutbox)
        .filter(EtaOutbox.sale_id == sale_id, EtaOutbox.doc_kind == "sale", EtaOutbox.uuid.isnot(None),
                EtaOutbox.status.in_(("queued", "submitted", "valid")))
        .order_by(EtaOutbox.id.desc())
        .first()
    )
    return row.uuid if row else ""


def _ingest_sales(db: Session, settings: dict, start: datetime, limit: int, now: datetime) -> int:
    """Queue a sale receipt for every sale since start that has none yet. Returns how many were queued."""
    have_sale = db.query(EtaOutbox.sale_id).filter(EtaOutbox.doc_kind == "sale", EtaOutbox.sale_id.isnot(None))
    sales = (
        db.query(Sale)
        .options(joinedload(Sale.items).joinedload(SaleItem.medicine), joinedload(Sale.branch), joinedload(Sale.customer))
        .filter(Sale.created_at >= start, Sale.status.in_(("completed", "refunded")), Sale.id.notin_(have_sale))
        .order_by(Sale.created_at, Sale.id)
        .limit(limit)
        .all()
    )
    branch_ids = _branch_ids(db)  # the branch list cannot change inside one batch, so it is read once
    for sale in sales:
        try:
            cfg = load_config(settings, sale.branch, branch_ids=branch_ids)
        except PrimaryBranchUndetermined as exc:
            _store_blocked_sale(db, sale, exc.message, now)
            continue
        _store(
            db, cfg=cfg, branch_id=sale.branch_id, kind="sale", sale_id=sale.id, return_id=None,
            receipt_number=sale.invoice_number,
            build=lambda prev, s=sale, c=cfg: build_sale_receipt(s, c, settings, prev),
            now=now,
        )
    return len(sales)


def _ingest_returns(db: Session, settings: dict, start: datetime, limit: int, now: datetime) -> tuple[int, int]:
    """Queue a return receipt for every return since start that has none, against its sale's receipt.
    Returns (queued, skipped)."""
    queued = skipped = 0
    have_return = db.query(EtaOutbox.return_id).filter(EtaOutbox.doc_kind == "return", EtaOutbox.return_id.isnot(None))
    returns = (
        db.query(SaleReturn)
        .options(joinedload(SaleReturn.items).joinedload(SaleReturnItem.medicine),
                 joinedload(SaleReturn.items).joinedload(SaleReturnItem.sale_item))
        .filter(SaleReturn.created_at >= start, SaleReturn.id.notin_(have_return))
        .order_by(SaleReturn.created_at, SaleReturn.id)
        .limit(limit)
        .all()
    )
    branch_ids = _branch_ids(db)  # read once for the whole batch, not once per row
    for ret in returns:
        if not ret.sale_id:
            skipped += 1  # a return with no invoice has no receipt to reference
            try:
                row_cfg = load_config(settings, db.get(Branch, ret.branch_id), branch_ids=branch_ids)
            except PrimaryBranchUndetermined:
                row_cfg = None
            _store_blocked_return(db, ret, row_cfg,
                                  "return without an invoice cannot reference a sale receipt", now)
            continue
        sale = (
            db.query(Sale)
            .options(joinedload(Sale.items).joinedload(SaleItem.medicine), joinedload(Sale.branch), joinedload(Sale.customer))
            .filter(Sale.id == ret.sale_id).first()
        )
        ref = _sale_receipt_uuid(db, sale.id)
        try:
            cfg = load_config(settings, sale.branch, branch_ids=branch_ids)
        except PrimaryBranchUndetermined as exc:
            _store_blocked_return(db, ret, None, exc.message, now)
            skipped += 1
            continue
        if not ref:
            # The sale was made before e-receipts started, or its receipt is blocked. Wait for the sale receipt.
            if db.query(EtaOutbox.id).filter(EtaOutbox.sale_id == sale.id, EtaOutbox.doc_kind == "sale").first():
                skipped += 1
                continue
            _store_blocked_return(db, ret, cfg, "the original sale has no ETA receipt (sold before e-receipts started)", now)
            skipped += 1
            continue
        _store(
            db, cfg=cfg, branch_id=ret.branch_id, kind="return", sale_id=sale.id, return_id=ret.id,
            receipt_number=f"RET-{ret.id}",
            build=lambda prev, r=ret, s=sale, c=cfg, u=ref: build_return_receipt(r, s, c, settings, prev, u),
            now=now,
        )
        queued += 1
    return queued, skipped


def _ingest_full_refunds(db: Session, settings: dict, start: datetime, limit: int, now: datetime) -> int:
    """Queue a credit note for whole-invoice refunds (status refunded, no SaleReturn rows). Returns how many."""
    queued = 0
    refunded = (
        db.query(Sale)
        .options(joinedload(Sale.items).joinedload(SaleItem.medicine), joinedload(Sale.branch), joinedload(Sale.customer))
        .filter(Sale.created_at >= start, Sale.status == "refunded")
        .order_by(Sale.id)
        .limit(limit)
        .all()
    )
    branch_ids = _branch_ids(db)  # read once for the whole batch
    for sale in refunded:
        if db.query(SaleReturn.id).filter(SaleReturn.sale_id == sale.id).first():
            continue
        if db.query(EtaOutbox.id).filter(EtaOutbox.doc_kind == "return", EtaOutbox.sale_id == sale.id).first():
            continue
        ref = _sale_receipt_uuid(db, sale.id)
        if not ref:
            continue
        try:
            cfg = load_config(settings, sale.branch, branch_ids=branch_ids)
        except PrimaryBranchUndetermined as exc:
            _store_blocked_return(db, SimpleNamespace(branch_id=sale.branch_id, sale_id=sale.id, id=None),
                                  None, exc.message, now)
            continue
        fake = SimpleNamespace(id=sale.id, created_at=now, refund_method=sale.payment_method)
        _store(
            db, cfg=cfg, branch_id=sale.branch_id, kind="return", sale_id=sale.id, return_id=None,
            receipt_number=f"REF-{sale.id}",
            build=lambda prev, s=sale, c=cfg, u=ref, f=fake: build_return_receipt(
                f, s, c, settings, prev, u, return_items=_full_refund_rows(s), receipt_number=f"REF-{s.id}"),
            now=now,
        )
        queued += 1
    return queued


def ingest(db: Session, now: Optional[datetime] = None, limit: int = 500) -> dict[str, int]:
    """Queue receipts for sales and returns made since eta_start_at. Returns counts by what happened."""
    from app.shared.services import get_settings_dict

    now = now or clock.now()
    settings = get_settings_dict(db)
    result = {"sales": 0, "returns": 0, "skipped": 0}
    cfg0 = load_config(settings)
    start = parse_start(settings)
    if not cfg0.enabled or start is None:
        return result

    result["sales"] = _ingest_sales(db, settings, start, limit, now)
    returns, skipped = _ingest_returns(db, settings, start, limit, now)
    result["returns"] += returns
    result["skipped"] += skipped
    # whole-invoice refunds come last, so a return receipt queued above wins over the credit note
    result["returns"] += _ingest_full_refunds(db, settings, start, limit, now)
    return result




def _branch_ids(db: Session) -> list[int]:
    """Every branch id, so the primary-branch setting is checked against the branches that exist (#2025)."""
    return [row[0] for row in db.query(Branch.id).order_by(Branch.id).all()]


def _block_rows(db: Session, rows: list[EtaOutbox], why: str, now: datetime) -> None:
    """Stop these rows: not sent, not retried, and the reason is what the owner reads on the e-invoice screen."""
    for r in rows:
        r.status = "blocked"
        r.last_error = why[:ERROR_TEXT_LIMIT]
        r.next_attempt_at = None
        r.updated_at = now
    db.commit()


def _store_blocked_sale(db: Session, sale, why: str, now: datetime) -> EtaOutbox:
    """A sale whose branch has no ETA identity to send under: blocked by name, never sent as another branch (#2025)."""
    row = EtaOutbox(branch_id=sale.branch_id, doc_kind="sale", sale_id=sale.id, return_id=None,
                    pos_serial="", receipt_number=sale.invoice_number, status="blocked",
                    last_error=why[:ERROR_TEXT_LIMIT], created_at=now, updated_at=now)
    db.add(row)
    db.commit()
    return row


def _store_blocked_return(db: Session, ret: SaleReturn, cfg: Optional[EtaConfig], why: str, now: datetime) -> None:
    db.add(EtaOutbox(branch_id=ret.branch_id, doc_kind="return", sale_id=ret.sale_id, return_id=ret.id,
                     pos_serial=(cfg.pos_serial if cfg is not None else ""), receipt_number=f"RET-{ret.id}", status="blocked",
                     last_error=why, created_at=now, updated_at=now))
    db.commit()


# --- retry blocked receipts -----------------------------------------------------
def _sale_for_receipt(db: Session, sale_id: Optional[int]) -> Optional[Sale]:
    """The sale a receipt is built from, with the rows the builder reads already loaded."""
    return (
        db.query(Sale)
        .options(joinedload(Sale.items).joinedload(SaleItem.medicine), joinedload(Sale.branch), joinedload(Sale.customer))
        .filter(Sale.id == sale_id).first()
    )


def _replace_blocked_row(db: Session, row: EtaOutbox, new: EtaOutbox, now: datetime) -> bool:
    """Swap a blocked row for its rebuilt copy. True when the copy queued and the old row is gone; otherwise the
    old row stays and carries the fresh reason."""
    if new.status == "queued":
        db.delete(db.get(EtaOutbox, row.id))
        db.commit()
        return True
    db.delete(db.get(EtaOutbox, new.id))  # still blocked: keep the old row, with the fresh reason
    row.last_error = new.last_error
    row.updated_at = now
    db.commit()
    return False


def _retry_blocked_sales(db: Session, settings: dict, now: datetime) -> int:
    """Rebuild every blocked sale receipt. Returns how many became queued."""
    fixed = 0
    rows = db.query(EtaOutbox).filter(EtaOutbox.status == "blocked", EtaOutbox.doc_kind == "sale").order_by(EtaOutbox.id).all()
    branch_ids = _branch_ids(db)  # once per pass, not once per row
    for row in rows:
        sale = _sale_for_receipt(db, row.sale_id)
        if sale is None:
            continue
        try:
            cfg = load_config(settings, sale.branch, branch_ids=branch_ids)
        except PrimaryBranchUndetermined as exc:
            _block_rows(db, [row], exc.message, now)
            continue
        new = _store(
            db, cfg=cfg, branch_id=row.branch_id, kind="sale", sale_id=sale.id, return_id=None,
            receipt_number=row.receipt_number,
            build=lambda prev, s=sale, c=cfg: build_sale_receipt(s, c, settings, prev),
            now=now,
        )
        if _replace_blocked_row(db, row, new, now):
            fixed += 1
    return fixed


def _retry_blocked_returns(db: Session, settings: dict, now: datetime) -> int:
    """Rebuild every blocked return receipt whose sale finally has a receipt to reference. Returns how many became
    queued.

    A return blocked because the sale was made before e-receipts started used to stay blocked forever: retry only
    looked at sales, and a return is never ingested twice. Moving eta_start_at earlier (or a fixed sale receipt)
    now brings it back."""
    fixed = 0
    branch_ids = _branch_ids(db)  # once per pass, not once per row
    returns = (
        db.query(EtaOutbox)
        .filter(EtaOutbox.status == "blocked", EtaOutbox.doc_kind == "return")
        .order_by(EtaOutbox.id)
        .all()
    )
    for row in returns:
        if not row.sale_id:
            continue  # a return with no invoice can never reference a sale receipt
        sale = _sale_for_receipt(db, row.sale_id)
        if sale is None:
            continue
        ref = _sale_receipt_uuid(db, sale.id)
        if not ref:
            continue  # the sale still has no receipt of its own
        try:
            cfg = load_config(settings, sale.branch, branch_ids=branch_ids)
        except PrimaryBranchUndetermined as exc:
            _block_rows(db, [row], exc.message, now)
            continue
        if row.return_id:
            ret = db.get(SaleReturn, row.return_id)
            if ret is None:
                continue
            build = lambda prev, r=ret, s=sale, c=cfg, u=ref: build_return_receipt(r, s, c, settings, prev, u)
            receipt_number = f"RET-{ret.id}"
        else:
            fake = SimpleNamespace(id=sale.id, created_at=now, refund_method=sale.payment_method)
            build = lambda prev, s=sale, c=cfg, u=ref, f=fake: build_return_receipt(
                f, s, c, settings, prev, u, return_items=_full_refund_rows(s), receipt_number=f"REF-{s.id}")
            receipt_number = f"REF-{sale.id}"
        new = _store(
            db, cfg=cfg, branch_id=row.branch_id, kind="return", sale_id=sale.id, return_id=row.return_id,
            receipt_number=receipt_number, build=build, now=now,
        )
        if _replace_blocked_row(db, row, new, now):
            fixed += 1
    return fixed


def retry_blocked(db: Session, now: Optional[datetime] = None) -> int:
    """Rebuild blocked sale and return receipts after the owner fixed settings or item codes. Returns how many
    became queued."""
    from app.shared.services import get_settings_dict

    now = now or clock.now()
    settings = get_settings_dict(db)
    return _retry_blocked_sales(db, settings, now) + _retry_blocked_returns(db, settings, now)


# --- reissue -------------------------------------------------------------------
def reissue(db: Session, outbox_id: int, now: Optional[datetime] = None) -> EtaOutbox:
    """Rebuild an invalid receipt with a new UUID and referenceOldUUID (ETA: "Re-submitting Invalid Receipts").

    The new receipt keeps the old previousUUID so the chain is not broken. Only sale receipts can be
    re-issued here; a return receipt is re-issued by fixing the cause and calling reissue again for it.
    """
    from app.shared.services import get_settings_dict

    now = now or clock.now()
    old = db.get(EtaOutbox, outbox_id)
    if old is None or old.status != "invalid" or not old.uuid:
        raise ValueError("only an invalid receipt can be re-issued")
    if old.doc_kind != "sale":
        raise ValueError("re-issue of return receipts is not supported yet")
    settings = get_settings_dict(db)
    sale = (
        db.query(Sale)
        .options(joinedload(Sale.items).joinedload(SaleItem.medicine), joinedload(Sale.branch), joinedload(Sale.customer))
        .filter(Sale.id == old.sale_id).first()
    )
    try:
        cfg = load_config(settings, sale.branch, branch_ids=_branch_ids(db))
    except PrimaryBranchUndetermined as exc:
        raise ReceiptBuildError([exc.message]) from exc
    doc = build_sale_receipt(sale, cfg, settings, old.previous_uuid, reference_old_uuid=old.uuid)
    problems = validate_receipt(doc)
    if problems:
        raise ReceiptBuildError(problems)
    new = EtaOutbox(
        branch_id=old.branch_id, doc_kind=old.doc_kind, sale_id=old.sale_id, return_id=old.return_id,
        pos_serial=cfg.pos_serial, receipt_number=old.receipt_number, uuid=doc["header"]["uuid"],
        previous_uuid=old.previous_uuid, reference_old_uuid=old.uuid, issued_at=old.issued_at,
        total_amount=float(doc["totalAmount"]), payload=to_wire_json(doc), status="queued",
        next_attempt_at=now, created_at=now, updated_at=now,
    )
    old.status = "superseded"
    old.updated_at = now
    with CHAIN_LOCK:
        chain = _chain_for_update(db, cfg.pos_serial)
        if chain.last_uuid == old.uuid:
            chain.last_uuid = new.uuid
        db.add(new)
        db.flush()
        _set_sale_status(db, new)
        db.commit()
    return new


# --- send ----------------------------------------------------------------------
def _body(rows: list[EtaOutbox], signer: Optional[Signer]) -> bytes:
    docs = [r.payload for r in rows]
    text = '{"receipts":[' + ",".join(docs) + "]"
    if signer is not None:
        digest = batch_hash([from_wire_json(p) for p in docs])
        value = signer.sign(digest)
        text += ',"signatures":[{"signatureType":"I","value":"' + value + '"}]'
    return (text + "}").encode("utf-8")


def _take_batch(rows: list[EtaOutbox]) -> list[EtaOutbox]:
    batch: list[EtaOutbox] = []
    size = 0
    for r in rows:
        add = len(r.payload.encode("utf-8")) + 1
        if batch and (len(batch) >= codes.MAX_RECEIPTS_PER_SUBMISSION or size + add > codes.MAX_SUBMISSION_BYTES - 5000):
            break
        batch.append(r)
        size += add
    return batch


def _renew_claim(db: Session, rows: list[EtaOutbox]) -> None:
    """Push the claim forward on rows a running cycle has not finished with.

    The claim is what stops two cycles from submitting the same receipt. It is CLAIM_SECONDS long, but a batch that
    ETA rejects falls back to one receipt per POST, and 500 of those on a slow ETA is hours: longer than the claim.
    A cycle must renew its own claim as it goes, or the next cycle takes rows it is still sending and ETA answers
    duplicate submission for a document that already arrived. Uses the real clock: `now` is the cycle's start, and
    the claim has to be relative to the moment it is written.
    """
    if not rows:
        return
    db.query(EtaOutbox).filter(EtaOutbox.id.in_([r.id for r in rows]), EtaOutbox.status == "queued").update(
        {EtaOutbox.next_attempt_at: clock.now() + timedelta(seconds=CLAIM_SECONDS)}, synchronize_session=False)
    db.commit()


def _fail_rows(db: Session, rows: list[EtaOutbox], message: str, now: datetime, retry_after: Optional[int] = None) -> None:
    for r in rows:
        r.attempts = (r.attempts or 0) + 1
        r.last_error = message[:ERROR_TEXT_LIMIT]
        r.next_attempt_at = now + timedelta(seconds=retry_after or _backoff(r.attempts))
        r.updated_at = now
    db.commit()


def _send(db: Session, client: EtaClient, signer: Optional[Signer], rows: list[EtaOutbox], now: datetime,
          keep_alive=None) -> dict[str, int]:
    stats = {"sent": 0, "rejected": 0, "retry": 0}
    try:
        result = client.submit(_body(rows, signer))
    except EtaRetryableError as exc:
        _fail_rows(db, rows, str(exc), now, exc.retry_after)
        stats["retry"] += len(rows)
        return stats
    except (EtaAuthError, SigningError) as exc:
        _fail_rows(db, rows, f"{type(exc).__name__}: {exc}", now, 1800)
        stats["retry"] += len(rows)
        return stats
    except EtaRejectedError as exc:
        if len(rows) > 1:
            # One bad receipt can sink the batch. Send them one by one to find it. This is the slow path (a POST per
            # receipt), so the claim is renewed before each one: the rest of the queue stays ours while we work.
            rest = list(rows)
            while rest:
                _renew_claim(db, rest)
                if keep_alive is not None:
                    keep_alive()
                one, rest = rest[0], rest[1:]
                for k, v in _send(db, client, signer, [one], now, keep_alive).items():
                    stats[k] += v
            return stats
        r = rows[0]
        r.status = "invalid"
        r.last_error = f"{exc.code} {exc}".strip()[:ERROR_TEXT_LIMIT]
        r.updated_at = now
        _set_sale_status(db, r)
        db.commit()
        stats["rejected"] += 1
        return stats

    accepted = {str(d.get("uuid")): d for d in result.accepted}
    rejected = {str(d.get("uuid")): d for d in result.rejected}
    for r in rows:
        r.attempts = (r.attempts or 0) + 1
        r.updated_at = now
        if r.uuid in rejected:
            err = rejected[r.uuid].get("error") or {}
            details = "; ".join(str(x.get("message", "")) for x in (err.get("details") or []))
            r.status = "invalid"
            r.last_error = f"{err.get('message', '')} {details}".strip()[:ERROR_TEXT_LIMIT]
            stats["rejected"] += 1
        elif r.uuid in accepted:
            r.status = "submitted"
            r.submission_uuid = result.submission_uuid
            r.long_id = str((accepted.get(r.uuid) or {}).get("longId") or "")
            r.last_error = ""
            r.next_attempt_at = None
            stats["sent"] += 1
        else:
            # ETA's reply mentioned this receipt in neither accepted nor rejected (truncated or proxied reply):
            # it was not submitted, so keep it queued with a backoff instead of polling for it forever.
            r.last_error = "ETA reply did not mention this receipt"
            r.next_attempt_at = now + timedelta(seconds=_backoff(r.attempts))
            stats["retry"] += 1
        _set_sale_status(db, r)
    db.commit()
    return stats


def process_due(db: Session, client_factory, signer_factory, now: Optional[datetime] = None) -> dict[str, int]:
    """Send every queued receipt that is due. `client_factory(cfg)` and `signer_factory(cfg)` build the I/O objects."""
    from app.shared.services import get_settings_dict

    now = now or clock.now()
    settings = get_settings_dict(db)
    totals = {"sent": 0, "rejected": 0, "retry": 0}
    if not load_config(settings).enabled:
        return totals
    due = (
        db.query(EtaOutbox)
        .filter(EtaOutbox.status == "queued", EtaOutbox.next_attempt_at <= now)
        .order_by(EtaOutbox.pos_serial, EtaOutbox.id)
        .with_for_update(skip_locked=True)
        .all()
    )
    if due:
        # Claim the rows before the network call. The worker loop and the owner's "run now" button are two cycles
        # that can overlap, and without a claim both submit the same receipt: ETA then answers 422 duplicate
        # submission, and the row sits in a retry loop for a document that already arrived. The claim is a short
        # committed transaction that pushes next_attempt_at out; a cycle that dies mid-send leaves its rows to come
        # back after CLAIM_SECONDS rather than staying claimed forever.
        db.query(EtaOutbox).filter(EtaOutbox.id.in_([r.id for r in due])).update(
            {EtaOutbox.next_attempt_at: now + timedelta(seconds=CLAIM_SECONDS)}, synchronize_session=False)
        db.commit()
    by_branch: dict[int, list[EtaOutbox]] = {}
    for r in due:
        by_branch.setdefault(r.branch_id, []).append(r)
    for branch_id, rows in by_branch.items():
        try:
            cfg = load_config(settings, db.get(Branch, branch_id), branch_ids=_branch_ids(db))
        except PrimaryBranchUndetermined as exc:
            # Nothing for this branch goes on the wire: the unsuffixed keys have no owner (#2025).
            _block_rows(db, rows, exc.message, now)
            continue
        missing = cfg.missing_for_submission()
        if missing:
            _fail_rows(db, rows, "waiting for ETA settings: " + ", ".join(missing), now, 1800)
            totals["retry"] += len(rows)
            continue
        client = client_factory(cfg)
        signer = signer_factory(cfg)
        pending = rows
        while pending:
            batch = _take_batch(pending)
            pending = pending[len(batch):]
            _renew_claim(db, pending)  # the queue behind this batch stays claimed while it is on the wire
            for k, v in _send(db, client, signer, batch, now, lambda rest=pending: _renew_claim(db, rest)).items():
                totals[k] += v
    return totals


def poll_submitted(db: Session, client_factory, now: Optional[datetime] = None) -> dict[str, int]:
    """Read ETA's verdict for submissions that were accepted but not yet validated."""
    from app.shared.services import get_settings_dict

    now = now or clock.now()
    settings = get_settings_dict(db)
    totals = {"valid": 0, "invalid": 0, "pending": 0}
    rows = db.query(EtaOutbox).filter(EtaOutbox.status == "submitted", EtaOutbox.submission_uuid != "").all()
    groups: dict[tuple[int, str], list[EtaOutbox]] = {}
    for r in rows:
        groups.setdefault((r.branch_id, r.submission_uuid), []).append(r)
    clients: dict[int, EtaClient] = {}
    for (branch_id, sub), members in groups.items():
        if branch_id not in clients:
            clients[branch_id] = client_factory(load_config(settings, db.get(Branch, branch_id)))
        try:
            statuses = {s.uuid: s for s in clients[branch_id].get_submission(sub)}
        except (EtaRetryableError, EtaAuthError, EtaRejectedError) as exc:
            log.warning("ETA status read failed: %s", type(exc).__name__)
            totals["pending"] += len(members)
            continue
        for r in members:
            st = statuses.get(r.uuid)
            if st is None or st.status.lower() == "inprogress":
                totals["pending"] += 1
                continue
            r.updated_at = now
            if st.status.lower() == "valid":
                r.status, r.long_id, r.last_error = "valid", st.long_id or r.long_id, ""
                totals["valid"] += 1
            else:
                r.status = "invalid"
                r.last_error = "; ".join(st.errors)[:ERROR_TEXT_LIMIT] or f"ETA status {st.status}"
                totals["invalid"] += 1
            _set_sale_status(db, r)
        db.commit()
    return totals


# --- status ----------------------------------------------------------------------
def queue_summary(db: Session, branch_id: Optional[int] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    now = now or clock.now()
    q = db.query(EtaOutbox)
    if branch_id is not None:
        q = q.filter(EtaOutbox.branch_id == branch_id)
    counts = {s: 0 for s in ("blocked", "queued", "submitted", "valid", "invalid", "superseded")}
    at_risk = 0
    oldest = None
    stuck: list[dict[str, Any]] = []
    for r in q.all():
        counts[r.status] = counts.get(r.status, 0) + 1
        if r.status in ("blocked", "queued", "invalid"):
            age = (now - r.created_at).total_seconds() / 3600 if r.created_at else 0
            if age >= AT_RISK_HOURS:
                at_risk += 1
            if oldest is None or (r.created_at and r.created_at < oldest):
                oldest = r.created_at
            # Stuck is a reading of the queue, not a state in the database: a receipt that has been tried ten times
            # or that is past ETA's 24-hour window is not going to send itself, and the owner needs to see it in one
            # list instead of counting rows.
            if r.status in ("blocked", "queued") and ((r.attempts or 0) >= STUCK_ATTEMPTS or age >= codes.SUBMIT_DEADLINE_HOURS):
                stuck.append({
                    "id": r.id,
                    "receipt_number": r.receipt_number or "",
                    "kind": r.doc_kind,
                    "status": r.status,
                    "attempts": r.attempts or 0,
                    "age_hours": round(age, 1),
                    "last_error": (r.last_error or "")[:300],
                })
    stuck.sort(key=lambda row: (-row["age_hours"], -row["attempts"]))
    return {"counts": counts, "at_risk": at_risk, "stuck": len(stuck), "stuck_attempts": STUCK_ATTEMPTS,
            "stuck_rows": stuck[:STUCK_ROWS_LIMIT],
            "oldest_unsent": oldest.isoformat() if oldest else None,
            "deadline_hours": codes.SUBMIT_DEADLINE_HOURS}


def run_once(db: Session, client_factory=None, signer_factory=None, now: Optional[datetime] = None) -> dict[str, Any]:
    """One full cycle: ingest, retry blocked, send, read verdicts."""
    from app.modules.finance.einvoice_signing import signer_from_command

    client_factory = client_factory or (lambda cfg: EtaClient(cfg))
    signer_factory = signer_factory or (lambda cfg: signer_from_command(cfg.signer_command))
    out: dict[str, Any] = {"ingest": ingest(db, now)}
    out["unblocked"] = retry_blocked(db, now)
    out["send"] = process_due(db, client_factory, signer_factory, now)
    out["poll"] = poll_submitted(db, client_factory, now)
    return out

