import csv
import io
import math
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Response, UploadFile
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core import clock
from app.core.concurrency import PRECONDITION_DETAIL, if_match_ok
from app.core.database import WRITE_LOCK, get_db
from app.models import Branch, Medicine, MedicineBatch, MedicineImage, StockMovement, Supplier, User
from app.core.permissions import can_see_cost
from app.schemas import MAX_MONEY, BatchCreate, MedicineCreate, MedicineUpdate
from app.shared.search import escape_like, normalize_query
from app.core.security import get_current_user, log_audit, require_roles
from app.shared.services import (
    D,
    medicine_etag,
    money_float,
    money_round,
    sanitize_csv_cell,
    serialize_medicine,
    strip_medicine_cost,
)

router = APIRouter()

MEDICINES_DEFAULT_LIMIT = 100
MEDICINES_MAX_LIMIT = 500
MAX_IMAGE_BYTES = 100 * 1024
MAX_CSV_IMPORT_BYTES = 5 * 1024 * 1024


def _for_viewer(user: User, items: list) -> list:
    """Serialized medicines as this user may see them: no cost for assistants and cashiers."""
    return items if can_see_cost(user) else [strip_medicine_cost(i) for i in items]


@router.get("/api/medicines")
def list_medicines(
    response: Response,
    search: str = Query(default=""),
    category: str = Query(default=""),
    dosage_form: str = Query(default=""),
    branch_id: Optional[int] = Query(default=None),
    include_inactive: bool = Query(default=False),
    low_stock_only: bool = Query(default=False),
    limit: int = Query(default=MEDICINES_DEFAULT_LIMIT, ge=1, le=MEDICINES_MAX_LIMIT),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """One page of the catalogue, ordered by name then id (stable, so pages never overlap).

    The body stays a plain list. `X-Total-Count` is the number of matches over all pages.
    Search treats % and _ literally and reads Arabic-Indic digits as ASCII digits.
    """
    q = db.query(Medicine)
    if not include_inactive:
        q = q.filter(Medicine.is_active == True)
    term = normalize_query(search)
    if term:
        like = f"%{escape_like(term)}%"
        q = q.filter(
            or_(
                Medicine.name_en.ilike(like, escape="\\"),
                Medicine.name_ar.ilike(like, escape="\\"),
                Medicine.brand_name.ilike(like, escape="\\"),
                Medicine.active_ingredient.ilike(like, escape="\\"),
                Medicine.barcode.ilike(like, escape="\\"),
            )
        )
    if category:
        q = q.filter(Medicine.category == category)
    if dosage_form:
        q = q.filter(Medicine.dosage_form == dosage_form)

    load_batches = selectinload(Medicine.batches).joinedload(MedicineBatch.branch)
    ordered = q.order_by(Medicine.name_en.asc(), Medicine.id.asc())
    if low_stock_only:
        # "low" depends on the batches, so it is decided after loading: filter first, then page.
        items = [serialize_medicine(m, branch_id) for m in ordered.options(load_batches).all()]
        items = [i for i in items if i["is_low_stock"]]
        response.headers["X-Total-Count"] = str(len(items))
        return _for_viewer(current_user, items[offset:offset + limit])

    response.headers["X-Total-Count"] = str(q.order_by(None).count())
    rows = ordered.options(load_batches).limit(limit).offset(offset).all()
    return _for_viewer(current_user, [serialize_medicine(m, branch_id) for m in rows])


@router.get("/api/medicines/{medicine_id}/image")
def get_medicine_image(medicine_id: int, db: Session = Depends(get_db)):
    """Public on purpose: <img> tags cannot send the login token. Box photos are not sensitive."""
    row = db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).first()
    if not row:
        raise HTTPException(status_code=404, detail="No image.")
    import base64
    header, _, b64 = row.data_url.partition(",")
    mime = header.split(";")[0].replace("data:", "") or "image/jpeg"
    return Response(content=base64.b64decode(b64), media_type=mime, headers={"Cache-Control": "public, max-age=86400"})


@router.put("/api/medicines/{medicine_id}/image")
def set_medicine_image(
    medicine_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    import base64
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    data_url = str(payload.get("data_url") or "")
    if not data_url.startswith(("data:image/jpeg;base64,", "data:image/png;base64,", "data:image/webp;base64,")):
        raise HTTPException(status_code=400, detail="Image must be JPEG, PNG or WebP.")
    try:
        raw = base64.b64decode(data_url.split(",", 1)[1], validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid image data.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Image is larger than 100 KB after resizing.")
    row = db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).first()
    if row:
        row.data_url = data_url
    else:
        db.add(MedicineImage(medicine_id=medicine_id, data_url=data_url))
    med.image_url = f"/api/medicines/{medicine_id}/image?v={int(clock.now().timestamp())}"
    log_audit(db, "MEDICINE_IMAGE_SET", "medicine", str(medicine_id), "Box photo updated", user=current_user)
    db.commit()
    return {"image_url": med.image_url}


@router.delete("/api/medicines/{medicine_id}/image")
def delete_medicine_image(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    med = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    db.query(MedicineImage).filter(MedicineImage.medicine_id == medicine_id).delete()
    med.image_url = ""
    log_audit(db, "MEDICINE_IMAGE_REMOVED", "medicine", str(medicine_id), "Box photo removed", user=current_user)
    db.commit()
    return {"image_url": ""}


@router.get("/api/medicines/barcode/{barcode}")
def lookup_medicine_by_barcode(
    barcode: str,
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    med = (
        db.query(Medicine)
        .options(joinedload(Medicine.batches).joinedload(MedicineBatch.branch))
        .filter(Medicine.barcode == barcode.strip())
        .first()
    )
    if not med:
        raise HTTPException(status_code=404, detail="No medicine found matching this barcode.")
    return _for_viewer(current_user, [serialize_medicine(med, branch_id)])[0]


def _csv_cost_columns(show_cost: bool, row: list) -> list:
    """The catalog CSV has the purchase price in column 11 (index 10); viewers without cost get no such column."""
    return row if show_cost else row[:10] + row[11:]


@router.get("/api/medicines/export/csv")
def export_medicines_csv(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    meds = db.query(Medicine).options(joinedload(Medicine.batches)).order_by(Medicine.id.asc()).all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    show_cost = can_see_cost(current_user)
    writer.writerow(
        _csv_cost_columns(show_cost, [
            "barcode",
            "name_en",
            "name_ar",
            "brand_name",
            "active_ingredient",
            "category",
            "manufacturer",
            "dosage_form",
            "strength",
            "package_size",
            "purchase_price",
            "selling_price",
            "min_stock",
            "requires_prescription",
            "storage_requirements",
        ])
    )
    for m in meds:
        writer.writerow(
            _csv_cost_columns(show_cost, [
                sanitize_csv_cell(m.barcode),
                sanitize_csv_cell(m.name_en),
                sanitize_csv_cell(m.name_ar),
                sanitize_csv_cell(m.brand_name),
                sanitize_csv_cell(m.active_ingredient),
                sanitize_csv_cell(m.category),
                sanitize_csv_cell(m.manufacturer),
                sanitize_csv_cell(m.dosage_form),
                sanitize_csv_cell(m.strength),
                sanitize_csv_cell(m.package_size),
                m.purchase_price,
                m.selling_price,
                m.min_stock,
                m.requires_prescription,
                sanitize_csv_cell(m.storage_requirements),
            ])
        )
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=medicines_catalog.csv"},
    )


@router.post("/api/medicines/import/csv")
async def import_medicines_csv(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    # Stream the upload with a hard cap so an oversized file is never held in memory in full.
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await file.read(256 * 1024)
        if not chunk:
            break
        size += len(chunk)
        if size > MAX_CSV_IMPORT_BYTES:
            raise HTTPException(status_code=400, detail="CSV file exceeds 5 MB limit.")
        chunks.append(chunk)
    try:
        raw = b"".join(chunks).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must be UTF-8 encoded.")

    rows = list(csv.DictReader(io.StringIO(raw)))
    # One batched lookup for every barcode in the file instead of one query per row.
    wanted = {(r.get("barcode") or "").strip() for r in rows} - {""}
    known: dict[str, Medicine] = {}
    wanted_list = list(wanted)
    for k in range(0, len(wanted_list), 500):
        for m in db.query(Medicine).filter(Medicine.barcode.in_(wanted_list[k:k + 500])).all():
            known[m.barcode] = m
    seen_rows: dict[str, int] = {}
    created = 0
    updated = 0
    for idx, row in enumerate(rows, start=2):
        barcode = (row.get("barcode") or "").strip()
        name_en = (row.get("name_en") or "").strip()
        if not barcode or not name_en:
            continue
        if barcode in seen_rows:
            raise HTTPException(status_code=400, detail=f"Duplicate barcode {barcode} in CSV rows {seen_rows[barcode]} and {idx}.")
        seen_rows[barcode] = idx
        try:
            p_price = float(row.get("purchase_price") or 0)
            s_price = float(row.get("selling_price") or 0)
            m_stock = int(row.get("min_stock") or 15)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid numeric value in CSV row {idx}.")
        if not (math.isfinite(p_price) and math.isfinite(s_price)):
            raise HTTPException(status_code=400, detail=f"Invalid numeric value in CSV row {idx}.")
        if p_price < 0 or s_price < 0 or m_stock < 0:
            raise HTTPException(status_code=400, detail=f"Negative price or stock not allowed in CSV row {idx}.")
        if p_price > MAX_MONEY or s_price > MAX_MONEY:
            raise HTTPException(status_code=400, detail=f"Price is too large in CSV row {idx}.")

        existing = known.get(barcode)
        if existing:
            existing.name_en = name_en
            existing.name_ar = (row.get("name_ar") or existing.name_ar).strip()
            existing.active_ingredient = (row.get("active_ingredient") or existing.active_ingredient).strip()
            existing.purchase_price = p_price
            existing.selling_price = s_price
            updated += 1
        else:
            db.add(
                Medicine(
                    barcode=barcode,
                    name_en=name_en,
                    name_ar=(row.get("name_ar") or name_en).strip(),
                    brand_name=(row.get("brand_name") or "").strip(),
                    active_ingredient=(row.get("active_ingredient") or "").strip(),
                    category=(row.get("category") or "General").strip(),
                    manufacturer=(row.get("manufacturer") or "").strip(),
                    dosage_form=(row.get("dosage_form") or "Tablet").strip(),
                    strength=(row.get("strength") or "").strip(),
                    package_size=(row.get("package_size") or "").strip(),
                    purchase_price=p_price,
                    selling_price=s_price,
                    min_stock=m_stock,
                    requires_prescription=str(row.get("requires_prescription", "")).lower() in ("true", "1", "yes"),
                    storage_requirements=(row.get("storage_requirements") or "Room temp (<25°C)").strip(),
                )
            )
            created += 1
    log_audit(db, "MEDICINES_IMPORTED", "medicine", details=f"CSV import: {created} created, {updated} updated.", user=current_user)
    db.commit()
    return {"created": created, "updated": updated}


@router.post("/api/medicines")
def create_medicine(
    payload: MedicineCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    if db.query(Medicine).filter(Medicine.barcode == payload.barcode.strip()).first():
        raise HTTPException(status_code=400, detail="A medicine with this barcode already exists.")
    if payload.manufacture_date and payload.expiry_date and payload.expiry_date <= payload.manufacture_date:
        raise HTTPException(status_code=400, detail="Expiry date must be after manufacture date.")

    med = Medicine(
        name_en=payload.name_en.strip(),
        name_ar=payload.name_ar.strip(),
        brand_name=payload.brand_name.strip(),
        active_ingredient=payload.active_ingredient.strip(),
        barcode=payload.barcode.strip(),
        category=payload.category.strip(),
        manufacturer=payload.manufacturer.strip(),
        dosage_form=payload.dosage_form.strip(),
        strength=payload.strength.strip(),
        package_size=payload.package_size.strip(),
        purchase_price=money_float(D(payload.purchase_price)),
        selling_price=money_float(D(payload.selling_price)),
        min_stock=payload.min_stock,
        storage_requirements=payload.storage_requirements.strip(),
        image_url=payload.image_url.strip(),
        requires_prescription=payload.requires_prescription,
        strips_per_box=payload.strips_per_box,
        tablets_per_strip=payload.tablets_per_strip,
    )
    db.add(med)
    db.flush()

    if payload.initial_quantity > 0:
        branch_id = payload.branch_id or current_user.branch_id
        if not branch_id:
            main_b = db.query(Branch).first()
            branch_id = main_b.id if main_b else 1
        exp = payload.expiry_date or (clock.today() + timedelta(days=365))
        batch_status = "expired" if exp <= clock.today() else "active"
        batch = MedicineBatch(
            medicine_id=med.id,
            branch_id=branch_id,
            batch_number=payload.batch_number or f"B{clock.now().strftime('%y%m%d')}-{med.id}",
            manufacture_date=payload.manufacture_date or clock.today(),
            expiry_date=exp,
            quantity=payload.initial_quantity,
            initial_quantity=payload.initial_quantity,
            purchase_price=med.purchase_price,
            selling_price=med.selling_price,
            status=batch_status,
        )
        db.add(batch)
        db.flush()
        db.add(
            StockMovement(
                medicine_id=med.id,
                batch_id=batch.id,
                branch_id=branch_id,
                movement_type="adjustment_in",
                quantity_change=payload.initial_quantity,
                unit_cost=med.purchase_price,
                reason="Initial stock on medicine creation",
                user_id=current_user.id,
            )
        )

    log_audit(db, "MEDICINE_CREATED", "medicine", str(med.id), f"Added {med.name_en} ({med.barcode})", user=current_user)
    db.commit()
    db.refresh(med)
    return serialize_medicine(med)


@router.put("/api/medicines/{medicine_id}")
def update_medicine(
    medicine_id: int,
    payload: MedicineUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:  # tag check and write are one step (row lock on PostgreSQL, process lock on SQLite)
        return _update_medicine_locked(medicine_id, payload, db, current_user, if_match)


def _update_medicine_locked(medicine_id, payload, db, current_user, if_match):
    med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    if not if_match_ok(if_match, medicine_etag(med)):
        raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)

    update_data = payload.model_dump(exclude_unset=True)
    if "barcode" in update_data:
        existing = db.query(Medicine).filter(Medicine.barcode == update_data["barcode"], Medicine.id != medicine_id).first()
        if existing:
            raise HTTPException(status_code=400, detail="Another medicine already uses this barcode.")
    price_changes = [
        f"{f}: {getattr(med, f, None)} -> {update_data[f]}"
        for f in ("selling_price", "purchase_price")
        if f in update_data and D(getattr(med, f, None)) != money_round(D(update_data[f]))
    ]
    for k, v in update_data.items():
        setattr(med, k, money_float(D(v)) if k in ("purchase_price", "selling_price") else v)
    if price_changes:
        log_audit(db, "MEDICINE_PRICE_CHANGED", "medicine", str(med.id), f"{med.name_en}: " + "; ".join(price_changes), user=current_user, severity="warning")

    log_audit(db, "MEDICINE_UPDATED", "medicine", str(med.id), f"Updated fields: {', '.join(update_data.keys())}", user=current_user)
    db.commit()
    db.refresh(med)
    return serialize_medicine(med)


@router.delete("/api/medicines/{medicine_id}")
def deactivate_medicine(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "inventory_manager"])),
    if_match: Optional[str] = Header(default=None),
):
    with WRITE_LOCK:
        med = db.query(Medicine).filter(Medicine.id == medicine_id).with_for_update().first()
        if not med:
            raise HTTPException(status_code=404, detail="Medicine not found.")
        if not if_match_ok(if_match, medicine_etag(med)):
            raise HTTPException(status_code=412, detail=PRECONDITION_DETAIL)
        med.is_active = False
        log_audit(db, "MEDICINE_DEACTIVATED", "medicine", str(med.id), f"Deactivated {med.name_en}", user=current_user)
        db.commit()
    return {"status": "deactivated", "id": medicine_id}


@router.post("/api/medicines/batches")
def add_medicine_batch(
    payload: BatchCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(["admin", "pharmacist", "inventory_manager"])),
):
    med = db.query(Medicine).filter(Medicine.id == payload.medicine_id).first()
    if not med:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    if payload.manufacture_date and payload.expiry_date <= payload.manufacture_date:
        raise HTTPException(status_code=400, detail="Expiry date must be after manufacture date.")
    if not db.query(Branch.id).filter(Branch.id == payload.branch_id).first():
        raise HTTPException(status_code=404, detail="Branch not found.")
    if payload.supplier_id is not None and not db.query(Supplier.id).filter(Supplier.id == payload.supplier_id).first():
        raise HTTPException(status_code=404, detail="Supplier not found.")
    if db.query(MedicineBatch.id).filter(
        MedicineBatch.medicine_id == payload.medicine_id,
        MedicineBatch.branch_id == payload.branch_id,
        MedicineBatch.batch_number == payload.batch_number,
        MedicineBatch.status == "active",
    ).first():
        raise HTTPException(status_code=400, detail=f"Batch '{payload.batch_number}' already exists for this medicine at this branch.")
    batch = MedicineBatch(
        medicine_id=payload.medicine_id,
        branch_id=payload.branch_id,
        supplier_id=payload.supplier_id,
        batch_number=payload.batch_number,
        manufacture_date=payload.manufacture_date,
        expiry_date=payload.expiry_date,
        quantity=payload.quantity,
        initial_quantity=payload.quantity,
        purchase_price=money_float(D(payload.purchase_price)),
        selling_price=money_float(D(payload.selling_price)) if payload.selling_price is not None else med.selling_price,
        status="expired" if payload.expiry_date <= clock.today() else "active",
    )
    db.add(batch)
    db.flush()
    db.add(
        StockMovement(
            medicine_id=med.id,
            batch_id=batch.id,
            branch_id=payload.branch_id,
            movement_type="purchase",
            quantity_change=payload.quantity,
            unit_cost=batch.purchase_price,
            reason=f"New batch {batch.batch_number} added",
            user_id=current_user.id,
        )
    )
    log_audit(db, "BATCH_ADDED", "batch", str(batch.id), f"Batch {batch.batch_number} (+{payload.quantity}) for {med.name_en}", user=current_user)
    db.commit()
    return {"id": batch.id, "batch_number": batch.batch_number, "quantity": batch.quantity}


@router.get("/api/medicines/{medicine_id}/history")
def medicine_history(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    movements = (
        db.query(StockMovement)
        .options(joinedload(StockMovement.branch), joinedload(StockMovement.user), joinedload(StockMovement.batch))
        .filter(StockMovement.medicine_id == medicine_id)
        .order_by(StockMovement.created_at.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": mv.id,
            "movement_type": mv.movement_type,
            "quantity_change": mv.quantity_change,
            **({"unit_cost": mv.unit_cost} if can_see_cost(current_user) else {}),
            "batch_number": mv.batch.batch_number if mv.batch else "",
            "branch_name_en": mv.branch.name_en if mv.branch else "",
            "reason": mv.reason,
            "user_name": mv.user.full_name_en if mv.user else "System",
            "created_at": mv.created_at.isoformat(),
        }
        for mv in movements
    ]
