"""Clinical Intelligence, Smart Alternatives/Generics, and GS1 2D Barcode API routes."""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, selectinload

from app.core import clock
from app.modules.catalog.clinical import (
    check_cart_safety,
    dataset_info,
    expand_ingredient_terms,
    find_lasa_matches,
    ingredient_search_terms,
    lasa_partner_ingredients,
    normalize_ingredient,
    normalize_strength,
    split_ingredients,
    tall_man_name,
)
from app.core.database import get_db
from app.modules.catalog.gs1 import parse_gs1_barcode
from app.shared.search import escape_like
from app.shared.services import get_settings_dict
from app.models import Branch, Customer, Medicine, MedicineBatch, User
from app.core.permissions import can_see_cost, is_owner
from app.core.security import log_audit, require_roles

router = APIRouter()

_CLINICAL_ROLES = ("admin", "pharmacist", "assistant")


class ClinicalCheckRequest(BaseModel):
    medicine_ids: list[int] = Field(default_factory=list, max_length=200)
    customer_id: Optional[int] = None


class ClinicalAckItem(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    rule_id: str = Field(default="", max_length=80)
    severity: str = Field(min_length=1, max_length=20)
    medicine_ids: list[int] = Field(default_factory=list, max_length=20)


class ClinicalAckRequest(BaseModel):
    alerts: list[ClinicalAckItem] = Field(min_length=1, max_length=50)
    context: str = Field(default="pos_sale", max_length=40)
    customer_id: Optional[int] = None
    sale_id: Optional[int] = None


def _resolve_branch_id(db: Session, current_user: User, requested_branch_id: Optional[int]) -> Optional[int]:
    if not is_owner(current_user):
        if not current_user.branch_id:
            raise HTTPException(status_code=403, detail="User is not assigned to a branch.")
        if requested_branch_id is not None and requested_branch_id != current_user.branch_id:
            raise HTTPException(status_code=403, detail="You can only work in your own branch.")
        return current_user.branch_id
    if requested_branch_id is not None:
        return requested_branch_id
    if current_user.branch_id is not None:
        return current_user.branch_id
    main_branch = (
        db.query(Branch)
        .filter(Branch.is_active == True)  # noqa: E712
        .order_by(Branch.is_main.desc(), Branch.id.asc())
        .first()
    )
    return main_branch.id if main_branch else None


def _serialize_alternative(med: Medicine, branch_id: Optional[int], show_cost: bool, today) -> dict:
    batches = med.batches or []
    sellable_in_branch = [
        b for b in batches
        if (branch_id is None or b.branch_id == branch_id)
        and b.status == "active"
        and b.quantity > 0
        and b.expiry_date > today
    ]
    sellable_in_branch.sort(key=lambda b: b.expiry_date)
    available_boxes = sum(b.quantity for b in sellable_in_branch)
    nearest_expiry = sellable_in_branch[0].expiry_date.isoformat() if sellable_in_branch else None

    by_other: dict[int, dict] = {}
    for b in batches:
        if branch_id is not None and b.branch_id == branch_id:
            continue
        if b.status != "active" or b.quantity <= 0 or b.expiry_date <= today:
            continue
        br = b.branch
        if br is not None and not br.is_active:
            continue
        entry = by_other.get(b.branch_id)
        if entry is None:
            entry = {
                "branch_id": b.branch_id,
                "branch_name_en": br.name_en if br else "",
                "branch_name_ar": br.name_ar if br else "",
                "available_boxes": 0,
            }
            by_other[b.branch_id] = entry
        entry["available_boxes"] += b.quantity

    other_branches = sorted(
        by_other.values(),
        key=lambda x: (-x["available_boxes"], x["branch_id"]),
    )

    data = {
        "id": med.id,
        "name_en": med.name_en,
        "name_ar": med.name_ar,
        "brand_name": med.brand_name,
        "active_ingredient": med.active_ingredient,
        "strength": med.strength,
        "dosage_form": med.dosage_form,
        "package_size": med.package_size,
        "barcode": med.barcode,
        "category": med.category,
        "selling_price": float(med.selling_price or 0.0),
        "requires_prescription": bool(med.requires_prescription),
        "available_boxes": available_boxes,
        "nearest_expiry": nearest_expiry,
        "other_branches": other_branches,
    }
    if show_cost:
        data["purchase_price"] = float(med.purchase_price or 0.0)
    return data


@router.get("/api/clinical/alternatives/{medicine_id}")
def get_medicine_alternatives(
    medicine_id: int,
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    effective_branch_id = _resolve_branch_id(db, current_user, branch_id)
    show_cost = can_see_cost(current_user)
    today = clock.today()

    load_batches = selectinload(Medicine.batches).joinedload(MedicineBatch.branch)
    source = (
        db.query(Medicine)
        .options(load_batches)
        .filter(Medicine.id == medicine_id)
        .first()
    )
    if not source:
        raise HTTPException(status_code=404, detail="Medicine not found.")

    src_norm_ing = normalize_ingredient(source.active_ingredient)
    src_ing_set = set(split_ingredients(source.active_ingredient))
    src_strength = normalize_strength(source.strength)
    src_cat = (source.category or "").strip().lower()

    # SQL pre-filter so a 50k-SKU catalog never loads all medicines & batches into memory.
    candidates: list[Medicine] = []
    if src_ing_set:
        terms = sorted(ingredient_search_terms(source.active_ingredient))
        if terms:
            like_conds = [Medicine.active_ingredient.ilike(f"%{escape_like(t)}%", escape="\\") for t in terms]
            candidates = (
                db.query(Medicine)
                .options(load_batches)
                .filter(Medicine.is_active == True, Medicine.id != medicine_id, or_(*like_conds))  # noqa: E712
                .limit(250)
                .all()
            )
    elif src_cat:
        candidates = (
            db.query(Medicine)
            .options(load_batches)
            .filter(
                Medicine.is_active == True,  # noqa: E712
                Medicine.id != medicine_id,
                func.lower(func.trim(Medicine.category)) == src_cat,
            )
            .limit(100)
            .all()
        )

    exact_generics: list[dict] = []
    therapeutic_peers: list[dict] = []

    for cand in candidates:
        cand_norm_ing = normalize_ingredient(cand.active_ingredient)
        cand_ing_set = set(split_ingredients(cand.active_ingredient))
        cand_strength = normalize_strength(cand.strength)

        if src_norm_ing and cand_norm_ing == src_norm_ing and cand_strength == src_strength:
            exact_generics.append(_serialize_alternative(cand, effective_branch_id, show_cost, today))
        elif src_ing_set and (cand_ing_set & src_ing_set):
            therapeutic_peers.append(_serialize_alternative(cand, effective_branch_id, show_cost, today))
        elif not src_ing_set and src_cat and (cand.category or "").strip().lower() == src_cat:
            therapeutic_peers.append(_serialize_alternative(cand, effective_branch_id, show_cost, today))

    sort_key = lambda item: (0 if item["available_boxes"] > 0 else 1, item["selling_price"], item["id"])
    exact_generics.sort(key=sort_key)
    therapeutic_peers.sort(key=sort_key)

    return {
        "source": _serialize_alternative(source, effective_branch_id, show_cost, today),
        "exact_generics": exact_generics,
        "therapeutic_peers": therapeutic_peers[:10],
    }


@router.post("/api/clinical/check")
def check_clinical_safety(
    payload: ClinicalCheckRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    del current_user  # authenticated & role-checked via dependency
    info = dataset_info()
    notice = {
        "dataset_version": info["version"],
        "review_status": info["review_status"],
        "notice_en": info["notice_en"],
        "notice_ar": info["notice_ar"],
    }
    # Owner switch (Settings > Alert Rules). On by default; the hint never blocks a sale either way.
    if get_settings_dict(db).get("clinical_alerts_enabled", "1") == "0":
        return {"alerts": [], "summary": {"critical": 0, "warning": 0, "info": 0}, "enabled": False, **notice}
    ids = [int(mid) for mid in dict.fromkeys(payload.medicine_ids)]
    medicines: list[Medicine] = []
    if ids:
        by_id = {
            m.id: m
            for m in db.query(Medicine).filter(Medicine.id.in_(ids)).all()
        }
        medicines = [by_id[mid] for mid in ids if mid in by_id]

    customer = None
    if payload.customer_id is not None:
        customer = db.query(Customer).filter(Customer.id == payload.customer_id).first()

    alerts = check_cart_safety(medicines, customer)
    summary = {
        "critical": sum(1 for a in alerts if a["severity"] == "critical"),
        "warning": sum(1 for a in alerts if a["severity"] == "warning"),
        "info": sum(1 for a in alerts if a["severity"] == "info"),
    }
    return {"alerts": alerts, "summary": summary, "enabled": True, **notice}


@router.post("/api/clinical/acknowledge", status_code=201)
def acknowledge_clinical_alerts(
    payload: ClinicalAckRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    """The POS reports which clinical alerts the pharmacist saw and sold through: the audit trail for
    the day someone asks why an interaction was dispensed. This only records - it never blocks a sale."""
    codes = sorted({a.code for a in payload.alerts})
    meds = sorted({mid for a in payload.alerts for mid in a.medicine_ids})
    worst_critical = any(a.severity == "critical" for a in payload.alerts)
    details = (
        f"{payload.context}: {len(payload.alerts)} clinical alert(s) acknowledged"
        + (f" on sale #{payload.sale_id}" if payload.sale_id else "")
        + (f" for customer #{payload.customer_id}" if payload.customer_id else "")
        + f"; codes {','.join(codes)}; medicines {','.join(str(m) for m in meds)}"
    )[:480]
    log_audit(db, "CLINICAL_ALERT_ACK", "sale" if payload.sale_id else "clinical_check",
              str(payload.sale_id or ""), details, user=current_user,
              severity="warning" if worst_critical else "info")
    db.commit()
    return {"logged": True, "alerts": len(payload.alerts)}


@router.get("/api/clinical/dataset")
def get_clinical_dataset_info(
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    """Version, review status and cited sources of the clinical reference data."""
    del current_user  # authenticated & role-checked via dependency
    return dataset_info()


@router.get("/api/clinical/lasa/{medicine_id}")
def get_lasa_matches(
    medicine_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    """Active catalog medicines whose generic name is confusable with this medicine's (FDA/ISMP list)."""
    del current_user  # authenticated & role-checked via dependency
    source = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not source:
        raise HTTPException(status_code=404, detail="Medicine not found.")
    partners = lasa_partner_ingredients(source.active_ingredient)
    if not partners:
        matches: list[Medicine] = []
    else:
        terms = sorted(expand_ingredient_terms(partners))
        like_conds = [Medicine.active_ingredient.ilike(f"%{escape_like(t)}%", escape="\\") for t in terms]
        candidates = (
            db.query(Medicine)
            .filter(Medicine.is_active == True, Medicine.id != medicine_id, or_(*like_conds))  # noqa: E712
            .limit(200)
            .all()
        )
        matches = find_lasa_matches(source, candidates)
    return {
        "medicine_id": source.id,
        "tall_man_name": tall_man_name(source.active_ingredient),
        "matches": [
            {
                "id": m.id,
                "name_en": m.name_en,
                "name_ar": m.name_ar,
                "active_ingredient": m.active_ingredient,
                "tall_man_name": tall_man_name(m.active_ingredient),
            }
            for m in matches
        ],
    }


@router.get("/api/clinical/parse-gs1")
def parse_gs1_endpoint(
    code: str = Query(..., min_length=1),
    branch_id: Optional[int] = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles(_CLINICAL_ROLES)),
):
    effective_branch_id = _resolve_branch_id(db, current_user, branch_id)
    parsed = parse_gs1_barcode(code)

    # A scanned pack answers to its GTIN-14: match the medicine by its barcode (EAN) or by the
    # canonical GTIN-14 the catalog import stores in Medicine.gtin, whichever the pack carries.
    candidates = [c for c in (parsed["gtin"], parsed["ean13"], code.strip()) if c]
    med = None
    if candidates:
        load_batches = selectinload(Medicine.batches).joinedload(MedicineBatch.branch)
        rows = (
            db.query(Medicine)
            .options(load_batches)
            .filter(  # noqa: E712
                Medicine.is_active == True,
                or_(Medicine.barcode.in_(candidates), Medicine.gtin.in_(candidates)),
            )
            .all()
        )
        by_barcode = {r.barcode: r for r in rows}
        by_gtin = {r.gtin: r for r in rows if r.gtin}
        for c in candidates:
            med = by_barcode.get(c) or by_gtin.get(c)
            if med:
                break

    med_summary = (
        _serialize_alternative(med, effective_branch_id, can_see_cost(current_user), clock.today())
        if med
        else None
    )
    return {**parsed, "medicine": med_summary}
