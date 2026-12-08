"""Writes a plan to the database in the caller's transaction. Nothing here commits: the service does, once, at the end."""
import datetime as dt
import json
from decimal import Decimal

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.permissions import has_role
from app.models import Branch, CatalogImportRun, Medicine, MedicineBatch, MedicinePriceHistory, StockMovement
from app.modules.catalog.importing.planner import Plan
from app.modules.catalog.price_change_guard import apply as guard_apply, apply_to_batch as guard_apply_to_batch
from app.modules.inventory.recall_service import is_recalled
from app.shared.services import ledger_row, money_float, movement_cost

_MONEY = ("purchase_price", "selling_price", "official_price")


def _db_value(f: str, v):
    return money_float(v) if f in _MONEY and v is not None else v


def _history(db: Session, med_id: int, field: str, old, new, rule: str, run: CatalogImportRun, eff, user_id, batch_id=None):
    db.add(MedicinePriceHistory(
        medicine_id=med_id, batch_id=batch_id, field=field,
        old_value=None if old is None else money_float(Decimal(str(old))), new_value=money_float(Decimal(str(new))),
        rule=rule, run_id=run.id, effective_date=eff, user_id=user_id))


def _apply_price(db: Session, med: Medicine, ch, run: CatalogImportRun, eff, user, approved: bool) -> dict:
    stats = {"official": 0, "selling": 0, "batches_capped": 0}
    user_id = getattr(user, "id", None)
    if ch.official_changed:
        _history(db, med.id, "official_price", ch.old_official, ch.new_official, ch.selling_rule if ch.old_official is None else "file", run, eff, user_id)
        med.official_price = money_float(ch.new_official)
        stats["official"] = 1
    med.official_price_updated_at = clock.now()
    if ch.selling_changed:
        # The shelf price moves through the one guarded entry point, never from here: it measures the move, raises the
        # same refusal the form raises and writes the history row itself. A writer of its own here is how the import
        # walked around the limit (#2383, #1973).
        row = guard_apply(db, med, ch.new_selling, approved=approved, source="import", user=user, run=run,
                          effective_date=eff, rule=ch.selling_rule)
        # apply() returns the history row it wrote, or None when the price did not actually move
        if row is not None:
            stats["selling"] = 1
    # Stock already on the shelf keeps its price on an increase; on a decrease it may not stay above the new official price.
    if ch.old_official is not None and ch.new_official < ch.old_official:
        batches = (db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id, MedicineBatch.status == "active",
                                                   MedicineBatch.selling_price.isnot(None)).all())
        for b in batches:
            if Decimal(str(b.selling_price)) > ch.new_official:
                # The lot is pulled down to the medicine's official price: a copy of a number that already entered
                # through the guard above, not a price of the lot's own (#2385, the last unguarded batch write). It goes
                # through the one batch-price entry point so the trace is written in one place, and `copy=True` says
                # the move is not measured - nobody chose this number for this lot, and measuring it would refuse an
                # official price cut the owner already made.
                row = guard_apply_to_batch(db, b, ch.new_official, approved=False, source="import", user=user, run=run,
                                           effective_date=eff, rule="capped", copy=True)
                if row is not None:
                    stats["batches_capped"] += 1
    return stats


def _branch_id(db: Session, user) -> int:
    bid = getattr(user, "branch_id", None)
    if bid:
        return bid
    first = db.query(Branch).order_by(Branch.id).first()
    return first.id if first else 1


def _write_lots(db: Session, med: Medicine, lots: list, branch_id: int, run: CatalogImportRun, user_id) -> int:
    """One batch and one stock movement per lot, the same records the Add medicine screen writes."""
    units = 0
    today = clock.today()
    for n, lot in enumerate(lots, start=1):
        qty, expiry = lot["quantity"], lot["expiry_date"]
        number = lot["batch_number"]
        if not number:
            # never invented here: a made-up number is not the lot a recall looks up (#1462)
            raise ApiError(400, "csv_batch_missing",
                           "Opening stock needs the batch number printed on the pack. Nothing was imported. / "
                           "الرصيد الافتتاحي محتاج رقم التشغيلة المطبوع على العبوة. لم يتم استيراد أي شيء.")
        if med.id is not None and is_recalled(db, med.id, number):
            raise ApiError(400, "batch_recalled", f"Lot {number} is under an open recall and cannot be added as opening stock. Nothing was imported.")
        batch = (db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == branch_id,
                                                MedicineBatch.batch_number == number, MedicineBatch.expiry_date == expiry,
                                                MedicineBatch.status == "active").first())
        if batch:  # the same lot is already on the shelf: add to it instead of opening a twin
            # add in SQL, not on the object: a sale committed between this transaction's read and its
            # write would otherwise be overwritten with an absolute number
            db.execute(
                update(MedicineBatch)
                .where(MedicineBatch.id == batch.id)
                .values(quantity=MedicineBatch.quantity + qty, initial_quantity=MedicineBatch.initial_quantity + qty)
            )
        else:
            batch = MedicineBatch(
                medicine_id=med.id, branch_id=branch_id, batch_number=number, expiry_date=expiry,
                quantity=qty, initial_quantity=qty, purchase_price=med.purchase_price or 0.0, selling_price=med.selling_price,
                status="expired" if expiry <= today else "active")
            db.add(batch)
            db.flush()
        db.add(StockMovement(
            medicine_id=med.id, batch_id=batch.id, branch_id=branch_id, movement_type="adjustment_in", **ledger_row(med, qty),
            **movement_cost(med.purchase_price or 0.0, med), reference_type="catalog_import", reference_id=run.id,
            reason="Opening stock from catalog import", user_id=user_id))
        units += qty
    return units


def execute(db: Session, plan: Plan, run: CatalogImportRun, user) -> dict:
    """Apply create/update items. Returns counters. `run` must already be flushed (it has an id)."""
    if plan.approved and not has_role(user, "admin"):
        # The import form's "allow large price changes" is a plain field and a pharmacist can send it. The approval is
        # the owner's: the guarded writer raises this same refusal, but only when it reaches the first price row, after
        # rows were created and updated. Refuse before the first write.
        raise ApiError(403, "price_change_needs_owner",
                       "Only the owner can approve a selling-price change past the limit.")
    user_id = getattr(user, "id", None)
    stats = {"created": 0, "updated": 0, "official_prices": 0, "selling_prices": 0, "batches_capped": 0, "opening_batches": 0, "opening_units": 0}
    branch_id = _branch_id(db, user)
    ids = [it.medicine_id for it in plan.items if it.action == "update" and it.medicine_id]
    meds = {}
    for k in range(0, len(ids), 500):
        for m in db.query(Medicine).filter(Medicine.id.in_(ids[k:k + 500])).all():
            meds[m.id] = m
    now = clock.now()
    for it in plan.items:
        if it.action == "create":
            d = it.data
            med = Medicine(
                barcode=d["barcode"], name_en=d["name_en"], name_ar=d["name_ar"], brand_name=d.get("brand_name", ""),
                active_ingredient=d.get("active_ingredient", ""), category=d.get("category", "General"),
                manufacturer=d.get("manufacturer", ""), dosage_form=d.get("dosage_form", "Tablet"),
                strength=d.get("strength", ""), package_size=d.get("package_size", ""),
                purchase_price=money_float(d["purchase_price"]), selling_price=money_float(d["selling_price"]),
                min_stock=d["min_stock"], requires_prescription=d.get("requires_prescription", False),
                storage_requirements=d.get("storage_requirements") or "Room temp (<25°C)",
                strips_per_box=d.get("strips_per_box", 1), tablets_per_strip=d.get("tablets_per_strip", 1),
                gtin=d.get("gtin") or None, egs_tax_code=d.get("egs_code", ""),
            )
            db.add(med)
            db.flush()
            it.medicine_id = med.id
            stats["created"] += 1
            if it.price:
                med.official_price = money_float(it.price.new_official)
                med.official_price_updated_at = now
                _history(db, med.id, "official_price", None, it.price.new_official, "set", run, it.effective_date, user_id)
                stats["official_prices"] += 1
            if it.lots:
                stats["opening_batches"] += len(it.lots)
                stats["opening_units"] += _write_lots(db, med, it.lots, branch_id, run, user_id)
            continue
        if it.action != "update":
            continue
        med = meds[it.medicine_id]
        for f, (_old, new) in it.changes.items():
            if f in ("selling_price", "official_price"):
                # A price is never a plain change: it moves through price_change_guard.apply, so the limit and the
                # history row cannot be skipped by a planner bug. This fired for real (#2383): a row with a selling
                # price and no official one reached this loop and wrote 68.00 -> 320.00 with no refusal and no trace.
                raise ApiError(500, "price_change_escaped_the_guard",
                               f"خطأ داخلي: تغيير «{f}» وصل لقايمة التغييرات العادية بدل حارس الأسعار، "
                               f"فالسطر ماتنفّذش والسعر ماتغيّرش")
            col = "egs_tax_code" if f == "egs_code" else f
            setattr(med, col, _db_value(f, new))
        if it.changes:
            stats["updated"] += 1
        if it.price:
            s = _apply_price(db, med, it.price, run, it.effective_date, user, plan.approved)
            stats["official_prices"] += s["official"]
            stats["selling_prices"] += s["selling"]
            stats["batches_capped"] += s["batches_capped"]
            if not it.changes:
                stats["updated"] += 1
        if it.lots:
            stats["opening_batches"] += len(it.lots)
            stats["opening_units"] += _write_lots(db, med, it.lots, branch_id, run, user_id)
            if not it.changes and not it.price:
                stats["updated"] += 1
    return stats


def summary_json(plan: Plan, stats: dict, limit: int = 200) -> str:
    skipped = [it.as_dict() for it in plan.items if it.action in ("error", "conflict", "unmatched", "held")]
    return json.dumps({"counts": plan.counts(), "stats": stats, "skipped": skipped[:limit], "skipped_total": len(skipped)}, ensure_ascii=False)
