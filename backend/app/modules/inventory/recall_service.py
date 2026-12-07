"""Batch recalls: opening a recall quarantines every branch's stock of that lot (status 'recalled', units kept, so the
normal 'active' filters stop selling, transferring and valuing it), lists where it is and who bought from it, and
closing it either releases the units back to sale or keeps them quarantined for return to the supplier or disposal.
Nothing is deleted and no quantity changes; returning or disposing uses the existing supplier return and expiry actions."""
from sqlalchemy.exc import IntegrityError
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.core.errors import ApiError
from app.core.database import WRITE_LOCK
from app.core.permissions import has_role, is_owner
from app.core.security import in_own_branch, log_audit
from app.models import (BatchRecall, BatchRecallItem, Branch, Medicine, MedicineBatch, Sale, SaleItem, SaleReturn,
                        SaleReturnItem, StockTransfer, User)
from app.shared.search import normalize_digits
from app.shared.stock import _size_in_tablets, tablets_per_box
from app.models.base import local_now

SOLD_LIMIT = 500  # newest sales shown per lot


def _norm(v: str) -> str:
    return (v or "").strip().lower()


def _line_tablets(qty: int, unit: str | None, pack: tuple, med) -> int:
    """Tablets a sold or returned line stands for, under the pack the line was sold with (the medicine's pack for a
    row from before packs were recorded). A unit that pack cannot express is counted as the pieces it was recorded in."""
    tpb, tps = int(pack[0] or 0), int(pack[1] or 0)
    if tpb <= 0:
        tpb, tps = tablets_per_box(med), max(1, med.tablets_per_strip or 1)
    try:
        return int(qty) * _size_in_tablets((unit or "box").strip().lower(), tpb, tps)
    except ValueError:
        return int(qty)


def _shape(tablets: int, per_box: int) -> dict:
    """A tablet count as the sheet prints it: whole boxes plus the loose tablets of an opened one."""
    per_box = max(1, per_box)
    return {"boxes": tablets // per_box, "loose": tablets % per_box, "tablets": tablets}


def is_recalled(db: Session, medicine_id: int, batch_number: str) -> bool:
    """True when an open recall covers this medicine and lot (used to refuse receiving it again)."""
    return db.query(BatchRecall.id).filter(
        BatchRecall.status == "open", BatchRecall.medicine_id == medicine_id,
        func.lower(BatchRecall.batch_number) == _norm(batch_number),
    ).first() is not None


def _units_now(db: Session, recalls: list, branch_id: int | None = None) -> dict:
    """Units still in quarantine per open recall as (whole units, loose tablets): what sits on its batches now (counts,
    adjustments and disposals change it after the recall opens). `units_quarantined` stays the quantity at the time of
    the recall. Loose tablets are counted apart, so a returned strip is never added to a box count.

    `branch_id` narrows the figure to one branch: a pharmacist reads the number their own shelves carry, the owner
    reads the chain's. A recall is the chain's, but the units behind the number are not (#1811)."""
    # a recall closed with `keep` still holds its units, so its live figure is asked for too (#1798)
    open_ids = [r.id for r in recalls if _still_holds(r)]
    live = {}
    if open_ids:
        q = (
            db.query(
                BatchRecallItem.recall_id,
                func.coalesce(func.sum(MedicineBatch.quantity), 0),
                func.coalesce(func.sum(MedicineBatch.loose_units), 0),
            )
            .join(MedicineBatch, MedicineBatch.id == BatchRecallItem.batch_id)
            .filter(BatchRecallItem.recall_id.in_(open_ids), MedicineBatch.status == "recalled")
        )
        if branch_id is not None:
            q = q.filter(BatchRecallItem.branch_id == branch_id)
        live = {rid: (int(boxes or 0), int(loose or 0)) for rid, boxes, loose in q.group_by(BatchRecallItem.recall_id).all()}
    return {r.id: live.get(r.id, (0, 0)) for r in recalls if _still_holds(r)}


def _still_holds(r: BatchRecall) -> bool:
    """Whether the recall's units are still in quarantine today: open, or closed with the units kept."""
    return r.status == "open" or (r.status == "closed" and (r.close_action or "") == "keep")


def _head(r: BatchRecall, units: int | None = None, held_now: int | None = None,
          loose: int | None = None, loose_now: int = 0) -> dict:
    """`units`/`loose` are passed by the list, which sums in SQL; otherwise the loaded items are summed."""
    return {
        "id": r.id, "medicine_id": r.medicine_id,
        "medicine_name_en": r.medicine.name_en if r.medicine else "", "medicine_name_ar": r.medicine.name_ar if r.medicine else "",
        "batch_number": r.batch_number, "reason": r.reason, "status": r.status, "close_action": r.close_action or "",
        "units_quarantined": units if units is not None else sum(i.quantity for i in r.items),
        "loose_quarantined": loose if loose is not None else sum(i.loose_units or 0 for i in r.items),
        # What is still in quarantine today. An open recall holds it; so does a recall closed with `keep`, which is the
        # close that leaves the batches recalled - dropping the number there told the pack-check that a lot whose units
        # are still sitting in quarantine had nothing held (#1798). A `release`-close holds nothing, so the figure is
        # None: there is no live number to give, and the screen says released instead.
        "units_held_now": held_now if _still_holds(r) else None,
        "loose_held_now": (loose_now or 0) if _still_holds(r) else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
        "closed_at": r.closed_at.isoformat() if r.closed_at else None,
    }


def create_recall(db: Session, current_user: User, payload) -> dict:
    with WRITE_LOCK:
        med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
        if not med:
            raise ApiError(404, "medicine_not_found", "Medicine not found.")
        number = payload.batch_number.strip()
        if not number:
            raise ApiError(400, "batch_number_required", "Batch number cannot be empty.")
        if is_recalled(db, med.id, number):
            raise ApiError(400, "recall_already_open", "This lot already has an open recall.")
        batches = db.query(MedicineBatch).filter(
            MedicineBatch.medicine_id == med.id, func.lower(MedicineBatch.batch_number) == _norm(number),
            MedicineBatch.status.in_(["active", "recalled"]),  # recalled: a lot kept in quarantine by an earlier closed recall is re-listed so releasing this one frees it
        ).with_for_update().all()
        recall = BatchRecall(medicine_id=med.id, batch_number=number, reason=payload.reason.strip(), status="open", created_by=current_user.id)
        db.add(recall)
        try:
            db.flush()
        except IntegrityError:  # a second worker opened the same lot first (the unique open-recall index fired)
            db.rollback()
            raise ApiError(400, "recall_already_open", "This lot already has an open recall.")
        for b in batches:
            db.add(BatchRecallItem(recall_id=recall.id, batch_id=b.id, branch_id=b.branch_id,
                                   quantity=b.quantity, loose_units=b.loose_units or 0))
            b.status = "recalled"
        log_audit(db, "BATCH_RECALL_OPENED", "recall", str(recall.id),
                  f"{med.name_en} lot {number}: {len(batches)} batches, {_units_text(sum(b.quantity for b in batches), sum(b.loose_units or 0 for b in batches))} quarantined", user=current_user)
        db.commit()
        db.refresh(recall)
        # the same rule as the list: whoever opens the recall reads the units they are answerable for
        boxes_now, loose_now = _units_now(db, [recall], None if is_owner(current_user) else current_user.branch_id).get(recall.id, (0, 0))
        return _head(recall, held_now=boxes_now, loose_now=loose_now)


def list_recalls(db: Session, current_user: User, status: str, limit: int, offset: int) -> tuple:
    """One page of recalls plus the full count, so the page can offer real pages instead of a silent cap.

    Each row's units are the units of the rows that person's sheet would list: a branch pharmacist reads their own
    branch, the owner reads the chain. A recall itself is the chain's, so every recall is listed for everyone - a
    branch that holds none of the lot reads 0, which is the truth about its shelves (#1811)."""
    scope = None if is_owner(current_user) else current_user.branch_id
    units_q = db.query(
        BatchRecallItem.recall_id.label("rid"),
        func.coalesce(func.sum(BatchRecallItem.quantity), 0).label("u"),
        func.coalesce(func.sum(BatchRecallItem.loose_units), 0).label("lu"),
    )
    if scope is not None:
        units_q = units_q.filter(BatchRecallItem.branch_id == scope)
    units = units_q.group_by(BatchRecallItem.recall_id).subquery()
    q = db.query(BatchRecall, units.c.u, units.c.lu).outerjoin(units, units.c.rid == BatchRecall.id).options(joinedload(BatchRecall.medicine))
    if status in ("open", "closed"):
        q = q.filter(BatchRecall.status == status)
    total = q.count()
    rows = q.order_by(BatchRecall.created_at.desc(), BatchRecall.id.desc()).offset(offset).limit(limit).all()
    now = _units_now(db, [r for r, _u, _l in rows], scope)
    return [_head(r, int(u or 0), now.get(r.id, (0, 0))[0], int(lu or 0), now.get(r.id, (0, 0))[1]) for r, u, lu in rows], total


def recall_detail(db: Session, current_user: User, recall_id: int) -> dict:
    r = db.query(BatchRecall).options(joinedload(BatchRecall.medicine), joinedload(BatchRecall.items).joinedload(BatchRecallItem.batch)).filter(BatchRecall.id == recall_id).first()
    if not r:
        raise ApiError(404, "recall_not_found", "Recall not found.")
    # The header counts exactly the rows the sheet lists. A branch pharmacist's sheet lists their branch, so its
    # header is that branch's units; the owner's sheet lists every branch, so the same figures add up to the chain's
    # (#1797). Before this, `units_held_now` was summed over the whole chain while the table below it showed one row,
    # and a pharmacist read "7 held" over a sheet holding 3.
    visible = [i for i in r.items if in_own_branch(current_user, i.branch_id)]
    branches = {b.id: b for b in db.query(Branch).filter(Branch.id.in_({i.branch_id for i in visible} or {0})).all()}
    boxes_now = sum(i.batch.quantity for i in visible if i.batch and i.batch.status == "recalled")
    loose_now = sum(i.batch.loose_units or 0 for i in visible if i.batch and i.batch.status == "recalled")
    out = _head(
        r,
        units=sum(i.quantity for i in visible),
        held_now=boxes_now,
        loose=sum(i.loose_units or 0 for i in visible),
        loose_now=loose_now,
    )
    out["batches"] = [
        {"batch_id": i.batch_id, "branch_id": i.branch_id,
         "branch_name_en": branches[i.branch_id].name_en if i.branch_id in branches else "",
         "branch_name_ar": branches[i.branch_id].name_ar if i.branch_id in branches else "",
         "quantity_at_recall": i.quantity, "quantity_now": i.batch.quantity if i.batch else 0,
         "loose_at_recall": i.loose_units or 0, "loose_now": (i.batch.loose_units or 0) if i.batch else 0,
         "batch_status": i.batch.status if i.batch else ""}
        for i in visible
    ]
    sold_q = (
        db.query(SaleItem, Sale).join(Sale, Sale.id == SaleItem.sale_id)
        .filter(SaleItem.medicine_id == r.medicine_id, func.lower(SaleItem.batch_number) == _norm(r.batch_number))
    )
    if not is_owner(current_user):  # narrow in SQL, before the cap: other branches' sales must not use up the limit
        sold_q = sold_q.filter(Sale.branch_id == (current_user.branch_id if current_user.branch_id is not None else -1))
    # the lot's own totals, in tablets, over every sale and every return: a recall sheet that counted only sales
    # would tell the pharmacist to call customers who already handed the packs back
    lot_batch_ids = [row[0] for row in db.query(MedicineBatch.id).filter(
        MedicineBatch.medicine_id == r.medicine_id,
        func.lower(MedicineBatch.batch_number) == _norm(r.batch_number)).all()]
    sold_all = (
        db.query(SaleItem.id, SaleItem.quantity, SaleItem.unit, SaleItem.tablets_per_box, SaleItem.tablets_per_strip)
        .join(Sale, Sale.id == SaleItem.sale_id)
        .filter(SaleItem.medicine_id == r.medicine_id, func.lower(SaleItem.batch_number) == _norm(r.batch_number))
    )
    if not is_owner(current_user):
        sold_all = sold_all.filter(Sale.branch_id == (current_user.branch_id if current_user.branch_id is not None else -1))
    sold_all = sold_all.all()
    sold_tablets = sum(_line_tablets(q, u, (tpb, tps), r.medicine) for _i, q, u, tpb, tps in sold_all)
    ret_q = (
        db.query(SaleReturnItem.quantity, SaleReturnItem.unit, SaleReturnItem.sale_item_id,
                 SaleItem.tablets_per_box, SaleItem.tablets_per_strip)
        .join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
        .outerjoin(SaleItem, SaleItem.id == SaleReturnItem.sale_item_id)
        .filter(SaleReturnItem.medicine_id == r.medicine_id, SaleReturnItem.batch_id.in_(lot_batch_ids or [-1]))
    )
    if not is_owner(current_user):  # the same branches the sold figure counts, so sold minus returned never goes negative
        ret_q = ret_q.filter(SaleReturn.branch_id == (current_user.branch_id if current_user.branch_id is not None else -1))
    returned_by_item: dict = {}
    returned_tablets = 0
    # a return can name the lot without naming an invoice (a customer who lost the receipt). It still brings units
    # back on the shelf, so the lot's still-out figure must count it - but no invoice line can show it, so the sheet
    # names it apart instead of leaving a difference between the header and the lines (#1673)
    returned_without_invoice = 0
    for q, u, sale_item_id, tpb, tps in ret_q.all():
        tabs = _line_tablets(q, u, (tpb, tps), r.medicine)
        returned_tablets += tabs
        if sale_item_id:
            returned_by_item[sale_item_id] = returned_by_item.get(sale_item_id, 0) + tabs
        else:
            returned_without_invoice += tabs
    sold = sold_q.order_by(Sale.created_at.desc(), Sale.id.desc()).limit(SOLD_LIMIT + 1).all()  # one extra row tells the page the list is capped
    sold = [(it, s) for it, s in sold if in_own_branch(current_user, s.branch_id)]
    out["sold_from_lot_truncated"] = len(sold) > SOLD_LIMIT
    sold = sold[:SOLD_LIMIT]
    per_box = tablets_per_box(r.medicine)
    show_contact = has_role(current_user, "admin", "pharmacist")  # customer contact details stay with the pharmacy staff
    lines = []
    for it, s in sold:
        line_tabs = _line_tablets(it.quantity, it.unit, (it.tablets_per_box, it.tablets_per_strip), r.medicine)
        back = min(line_tabs, returned_by_item.get(it.id, 0))
        lines.append({
            "sale_id": s.id, "invoice_number": s.invoice_number, "branch_id": s.branch_id, "status": s.status,
            "sold_at": s.created_at.isoformat() if s.created_at else None, "quantity": it.quantity, "unit": it.unit,
            "returned": _shape(back, per_box), "still_out": _shape(line_tabs - back, per_box),
            "customer_name": (s.customer_name or "") if show_contact else "",
            "customer_phone": (s.customer_phone or "") if show_contact else "",
        })
    out["sold_from_lot"] = lines
    # the three figures the sheet is read for: what went out, what came back, and what is still with customers
    out["lot_totals"] = {
        "sold": _shape(sold_tablets, per_box),
        "returned": _shape(returned_tablets, per_box),
        "still_out": _shape(max(0, sold_tablets - returned_tablets), per_box),
        # the part of `returned` that no invoice line below can account for: what reconciles the header with the list
        "returned_without_invoice": _shape(returned_without_invoice, per_box),
    }
    # Units of this lot that were shipped and have not arrived yet sit on no shelf, so the sheet did not count them at
    # all: a lot of 5 with 2 in transit read as "3, complete" and the pharmacy reported that figure to the supplier
    # (#1796). The sheet counts the units the lot is answerable for, so the in-transit ones get a line per receiving
    # branch with the transfer number, and the header adds them beside what is still on a shelf. Whether they are
    # sellable or not is a different question: a recalled lot is answerable for them either way.
    transit: dict = {}
    for t in (db.query(StockTransfer)
              .filter(StockTransfer.medicine_id == r.medicine_id,
                      func.lower(StockTransfer.batch_number) == _norm(r.batch_number),
                      StockTransfer.status == "in_transit")
              .order_by(StockTransfer.id.asc()).all()):
        # a shipment this person has no end of is not theirs to read: a branch sees what it sent and what it is owed
        if not (in_own_branch(current_user, t.to_branch_id) or in_own_branch(current_user, t.from_branch_id)):
            continue
        row = transit.setdefault(t.to_branch_id, {"to_branch_id": t.to_branch_id, "transfer_numbers": [], "tablets": 0})
        row["transfer_numbers"].append(t.transfer_number)
        row["tablets"] += _line_tablets(t.quantity, t.unit,
                                        (per_box, int(getattr(r.medicine, "tablets_per_strip", 1) or 1)), r.medicine)
    transit_branches = {b.id: b for b in db.query(Branch).filter(Branch.id.in_(set(transit) or {0})).all()}
    out["in_transit"] = [
        {
            **row,
            "to_branch_name_en": transit_branches[row["to_branch_id"]].name_en if row["to_branch_id"] in transit_branches else "",
            "to_branch_name_ar": transit_branches[row["to_branch_id"]].name_ar if row["to_branch_id"] in transit_branches else "",
            **_shape(row["tablets"], per_box),
        }
        for row in transit.values()
    ]
    transit_tablets = sum(row["tablets"] for row in transit.values())
    out["units_in_transit"] = _shape(transit_tablets, per_box)
    # the figure the sheet is read for: on a shelf plus on its way, never one without the other
    out["units_accounted_now"] = _shape(boxes_now * per_box + loose_now + transit_tablets, per_box)
    return out


def recall_lookup(db: Session, current_user: User, barcode: str, batch_number: str) -> dict:
    """A pharmacist holding a physical pack has its barcode and lot number, not our ids: is that lot
    recalled, and where does it sit? Answers the latest recall (open or closed) plus the lot's batches."""
    code = normalize_digits(barcode).strip()
    from app.modules.catalog.medicines_service import _barcode_forms  # a carton GTIN-14 is the stored EAN-13
    med = db.query(Medicine).filter(Medicine.barcode.in_(_barcode_forms(code))).order_by(Medicine.barcode != code, Medicine.id).first()  # inactive too: a recall can outlive a deletion
    if not med:
        raise ApiError(404, "medicine_barcode_not_found", "No medicine found matching this barcode.")
    number = _norm(batch_number)
    recall = (
        db.query(BatchRecall).options(joinedload(BatchRecall.medicine))
        .filter(BatchRecall.medicine_id == med.id, func.lower(BatchRecall.batch_number) == number)
        .order_by(BatchRecall.created_at.desc(), BatchRecall.id.desc())  # the latest recall of the lot answers
        .first()
    )
    batches = (
        db.query(MedicineBatch, Branch)
        .join(Branch, Branch.id == MedicineBatch.branch_id)
        .filter(MedicineBatch.medicine_id == med.id, func.lower(MedicineBatch.batch_number) == number)
        .order_by(MedicineBatch.expiry_date.asc(), MedicineBatch.id.asc())
        .all()
    )
    rows = [
        {"batch_id": b.id, "branch_id": br.id, "branch_name_en": br.name_en, "branch_name_ar": br.name_ar,
         "quantity": b.quantity, "loose_units": b.loose_units or 0, "status": b.status,
         "expiry_date": b.expiry_date.isoformat() if b.expiry_date else None}
        for b, br in batches if in_own_branch(current_user, b.branch_id)
    ]
    # The one screen a pharmacist asks "how much of this lot is still held", answered from the batches this person can
    # see: a lot still sitting in quarantine counts whatever the recall's status says (#1798).
    held_boxes = sum(r["quantity"] for r in rows if r["status"] == "recalled")
    held_loose = sum(r["loose_units"] for r in rows if r["status"] == "recalled")
    return {
        "medicine_id": med.id, "medicine_name_en": med.name_en, "medicine_name_ar": med.name_ar,
        "barcode": code, "batch_number": (batch_number or "").strip(),
        "recall": _head(recall, held_now=held_boxes, loose_now=held_loose) if recall else None,
        "batches": rows,
    }


def _units_text(boxes: int, loose: int) -> str:
    # loose tablets of opened boxes are stock too; a box-only count reads as "0 units" for a loose-only batch
    return f"{boxes} units" + (f" + {loose} loose tablets" if loose else "")


def close_recall(db: Session, current_user: User, recall_id: int, action: str) -> dict:
    with WRITE_LOCK:
        r = db.query(BatchRecall).options(joinedload(BatchRecall.items), joinedload(BatchRecall.medicine)).filter(BatchRecall.id == recall_id).with_for_update(of=BatchRecall).first()
        if not r:
            raise ApiError(404, "recall_not_found", "Recall not found.")
        if r.status != "open":
            raise ApiError(400, "recall_already_closed", "This recall is already closed.")
        chain_wide = is_owner(current_user) or has_role(current_user, "admin")
        scope = None if chain_wide else current_user.branch_id  # a branch user acts on their own branch only
        released = 0
        released_loose = 0
        if action == "release":
            for i in r.items:
                if scope is not None and i.branch_id != scope:
                    continue
                b = db.query(MedicineBatch).filter(MedicineBatch.id == i.batch_id).with_for_update().first()
                if b and b.status == "recalled":  # a batch already returned or disposed in the meantime is left as it is
                    b.status = "active"
                    released += b.quantity
                    released_loose += b.loose_units or 0
        db.flush()  # the sessions run without autoflush: the remaining check must see the flips above
        remaining = False
        if scope is not None:
            remaining = any(
                st == "recalled"
                for (st,) in db.query(MedicineBatch.status).filter(MedicineBatch.id.in_([i.batch_id for i in r.items] or {0})).all()
            )
        if scope is None or not remaining:
            r.status, r.close_action, r.closed_by, r.closed_at = "closed", action, current_user.id, local_now()
            log_audit(db, "BATCH_RECALL_CLOSED", "recall", str(r.id), f"{action}, {_units_text(released, released_loose)} released", user=current_user)
        else:  # the branch's part is done but other branches are still quarantined: the recall stays open
            log_audit(db, "BATCH_RECALL_CLOSED", "recall", str(r.id),
                      f"{action}, branch {scope}: {_units_text(released, released_loose)} released; other branches still quarantined", user=current_user)
        db.commit()
        boxes_now, loose_now = _units_now(db, [r]).get(r.id, (0, 0))
        out = _head(r, held_now=boxes_now, loose_now=loose_now)
        out["units_released"] = released
        out["units_released_loose"] = released_loose
        out["closed"] = r.status == "closed"
        return out
