"""Local EPTTS bookkeeping: check a scanned pack, record the packs of a sale, report sync age.

This does not talk to EDA (no pharmacy API exists in Phase 1). It stops a second sale of the same pack,
keeps the serial per sold pack, and queues the dispense/return events for export.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core import clock
from app.models import EpttsEvent, Medicine, Sale, SaleItem, SaleItemSerial
from app.modules.eptts.gs1 import Gs1Error, PackCode, expiry_problem, parse, parse_scan

WARN_HOURS = 24  # EDA's own agent forces a reconnect at 48 hours
CRITICAL_HOURS = 40


def pack_state(db: Session, code: PackCode) -> dict[str, Any]:
    rows = db.query(SaleItemSerial).filter(
        SaleItemSerial.gtin == code.gtin, SaleItemSerial.serial == code.serial, SaleItemSerial.status == "sold"
    ).all()
    whole = any(r.units_sold == 0 for r in rows)
    return {"sold_whole": whole, "units_sold": sum(r.units_sold for r in rows), "sales": sorted({r.sale_id for r in rows})}


def check_scan(db: Session, scan: str, today=None) -> dict[str, Any]:
    """Local check only. `ok` means PharmaCore sees no reason to block; it does not mean EDA verified the pack."""
    code, unreadable = parse_scan(scan)
    if unreadable is not None:
        return {"ok": False, "reason": "unreadable", "detail": unreadable, "verified_by": "local"}
    problem = expiry_problem(code, today)
    state = pack_state(db, code)
    med = db.query(Medicine).filter(Medicine.barcode.in_([code.gtin, code.gtin.lstrip("0")])).first()
    reason = ""
    if problem:
        reason = "expired"
    elif state["sold_whole"]:
        reason = "already_dispensed"
    elif med is None:
        reason = "unknown_gtin"
    return {
        "ok": not reason, "reason": reason, "verified_by": "local",
        "gtin": code.gtin, "serial": code.serial, "batch": code.batch, "expiry": code.expiry.isoformat(),
        "medicine_id": med.id if med else None, "state": state,
    }


def record_packs(db: Session, sale_id: int, packs: list[dict[str, Any]], now: Optional[datetime] = None) -> list[SaleItemSerial]:
    """Store the scanned packs of a completed sale and queue a dispense event for each. All or nothing."""
    now = now or clock.now()
    sale = db.get(Sale, sale_id)
    if sale is None:
        raise ValueError("sale not found")
    out: list[SaleItemSerial] = []
    for p in packs:
        code = parse(p["scan"])
        item = db.get(SaleItem, p["sale_item_id"]) if p.get("sale_item_id") else None
        if item is not None and item.sale_id != sale_id:
            raise ValueError("sale item belongs to another sale")
        units = int(p.get("units") or 0)
        if units < 0:
            raise ValueError("units must be zero or more")
        state = pack_state(db, code)
        if state["sold_whole"]:
            raise ValueError(f"pack {code.serial} was already dispensed")
        row = SaleItemSerial(
            sale_id=sale_id, sale_item_id=item.id if item else None, medicine_id=item.medicine_id if item else None,
            gtin=code.gtin, serial=code.serial, batch=code.batch, expiry=code.expiry, units_sold=units, created_at=now,
        )
        db.add(row)
        db.add(EpttsEvent(event_type="dispense", branch_id=sale.branch_id, sale_id=sale_id, gtin=code.gtin,
                          serial=code.serial, batch=code.batch, units=units, occurred_at=now, created_at=now))
        db.flush()  # a second row for the same pack in this request must see the first
        out.append(row)
    db.commit()
    return out


def record_return(db: Session, sale_id: int, now: Optional[datetime] = None, sale_item_ids: Optional[list[int]] = None,
                  commit: bool = True) -> int:
    """Mark the packs of a sale as returned and queue a return event for each. Returns how many packs.

    sale_item_ids limits it to the packs recorded on those invoice lines (a partial return that gave a whole line back).
    commit=False lets the caller's own transaction (a refund or return) carry the change, so money and packs stay together."""
    now = now or clock.now()
    sale = db.get(Sale, sale_id)
    q = db.query(SaleItemSerial).filter(SaleItemSerial.sale_id == sale_id, SaleItemSerial.status == "sold")
    if sale_item_ids is not None:
        if not sale_item_ids:
            return 0
        q = q.filter(SaleItemSerial.sale_item_id.in_(sale_item_ids))
    rows = q.all()
    for r in rows:
        r.status = "returned"
        db.add(EpttsEvent(event_type="return", branch_id=sale.branch_id, sale_id=sale_id, gtin=r.gtin, serial=r.serial,
                          batch=r.batch, units=r.units_sold, occurred_at=now, created_at=now))
    if commit:
        db.commit()
    return len(rows)


def sync_status(db: Session, branch_id: Optional[int] = None, now: Optional[datetime] = None) -> dict[str, Any]:
    now = now or clock.now()
    q = db.query(func.count(EpttsEvent.id), func.min(EpttsEvent.created_at)).filter(EpttsEvent.status.in_(("pending", "failed")))
    if branch_id is not None:
        q = q.filter(EpttsEvent.branch_id == branch_id)
    pending, oldest = q.one()
    age = round((now - oldest).total_seconds() / 3600, 1) if oldest else 0.0
    level = "critical" if age >= CRITICAL_HOURS else "warning" if age >= WARN_HOURS else "ok"
    return {"pending": int(pending or 0), "oldest_pending_hours": age, "level": level,
            "warn_after_hours": WARN_HOURS, "critical_after_hours": CRITICAL_HOURS,
            "note": "PharmaCore keeps these events; EDA has no pharmacy API in Phase 1, so export or the EDA agent sends them."}


def mark_exported(db: Session, event_ids: list[int]) -> int:
    n = 0
    for e in db.query(EpttsEvent).filter(EpttsEvent.id.in_(event_ids), EpttsEvent.status.in_(("pending", "failed"))).all():
        e.status = "exported"
        n += 1
    db.commit()
    return n
