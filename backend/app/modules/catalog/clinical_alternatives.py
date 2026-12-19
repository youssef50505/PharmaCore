"""Generic and therapeutic alternatives: which branch a request may look at, one alternative as the API shows it, and the alternatives list for a medicine."""

from typing import Optional

from app.core.error_codes import STATUS_CODES
from app.core.errors import ApiError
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
from app.modules.catalog.gs1 import parse_gs1_barcode
from app.shared.search import escape_like
from app.shared.services import get_settings_dict
from app.models import Branch, Customer, Medicine, MedicineBatch, User
from app.core.permissions import can_see_cost, is_owner
from app.core.security import log_audit


def _http(status: int, detail: str):
    """Refuse with the same envelope a bare HTTPException produced: same status, same detail, and the
    status default code the error handler would have picked. Business rules live in service modules, and
    those may not raise a bare HTTPException (test_error_envelope enforces it), so the raise goes through
    ApiError without changing a byte of the response body."""
    raise ApiError(status, STATUS_CODES[status], detail)


def _resolve_branch_id(db: Session, current_user: User, requested_branch_id: Optional[int]) -> Optional[int]:
    if not is_owner(current_user):
        if not current_user.branch_id:
            raise _http(403, "User is not assigned to a branch.")
        if requested_branch_id is not None and requested_branch_id != current_user.branch_id:
            raise _http(403, "You can only work in your own branch.")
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


def _sellable_in_branch(batches, branch_id: Optional[int], today) -> list:
    """The batches this branch can sell today: active, not empty, not expired, soonest expiry first."""
    # an opened box holds no whole boxes but still holds tablets, and those tablets are stock the counter can sell:
    # a batch with only loose tablets left is available, not out of stock
    sellable = [
        b for b in batches
        if (branch_id is None or b.branch_id == branch_id)
        and b.status == "active"
        and (b.quantity > 0 or (b.loose_units or 0) > 0)
        and b.expiry_date > today
    ]
    sellable.sort(key=lambda b: b.expiry_date)
    return sellable


def _other_branch_stock(batches, branch_id: Optional[int], today) -> list:
    """What the other active branches hold of this medicine, fullest first."""
    by_other: dict[int, dict] = {}
    for b in batches:
        if branch_id is not None and b.branch_id == branch_id:
            continue
        if b.status != "active" or (b.quantity <= 0 and (b.loose_units or 0) <= 0) or b.expiry_date <= today:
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
                "available_loose_units": 0,
            }
            by_other[b.branch_id] = entry
        entry["available_boxes"] += b.quantity
        entry["available_loose_units"] += b.loose_units or 0

    return sorted(
        by_other.values(),
        key=lambda x: (-x["available_boxes"], x["branch_id"]),
    )


def _serialize_alternative(med: Medicine, branch_id: Optional[int], show_cost: bool, today) -> dict:
    batches = med.batches or []
    sellable_in_branch = _sellable_in_branch(batches, branch_id, today)
    available_boxes = sum(b.quantity for b in sellable_in_branch)
    available_loose_units = sum(b.loose_units or 0 for b in sellable_in_branch)
    nearest_expiry = sellable_in_branch[0].expiry_date.isoformat() if sellable_in_branch else None
    other_branches = _other_branch_stock(batches, branch_id, today)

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
        # the loose tablets of opened boxes, counted separately: 0 boxes with 5 loose tablets is stock, not nothing
        "available_loose_units": available_loose_units,
        "nearest_expiry": nearest_expiry,
        "other_branches": other_branches,
    }
    if show_cost:
        data["purchase_price"] = float(med.purchase_price or 0.0)
    return data


def _classify_alternatives(candidates, src_norm_ing: str, src_ing_set: set, src_strength, src_cat: str,
                           branch_id: Optional[int], show_cost: bool, today) -> tuple[list, list]:
    """Split the candidates into exact generics and therapeutic peers, each serialized for the API, best first."""
    exact_generics: list[dict] = []
    therapeutic_peers: list[dict] = []

    for cand in candidates:
        cand_norm_ing = normalize_ingredient(cand.active_ingredient)
        cand_ing_set = set(split_ingredients(cand.active_ingredient))
        cand_strength = normalize_strength(cand.strength)

        if src_norm_ing and cand_norm_ing == src_norm_ing and cand_strength == src_strength:
            exact_generics.append(_serialize_alternative(cand, branch_id, show_cost, today))
        elif src_ing_set and (cand_ing_set & src_ing_set):
            therapeutic_peers.append(_serialize_alternative(cand, branch_id, show_cost, today))
        elif not src_ing_set and src_cat and (cand.category or "").strip().lower() == src_cat:
            therapeutic_peers.append(_serialize_alternative(cand, branch_id, show_cost, today))

    sort_key = lambda item: (0 if item["available_boxes"] > 0 else 1, item["selling_price"], item["id"])
    exact_generics.sort(key=sort_key)
    therapeutic_peers.sort(key=sort_key)
    return exact_generics, therapeutic_peers


def medicine_alternatives(db: Session, medicine_id: int, branch_id: Optional[int], current_user: User) -> dict:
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
        raise _http(404, "Medicine not found.")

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

    exact_generics, therapeutic_peers = _classify_alternatives(
        candidates, src_norm_ing, src_ing_set, src_strength, src_cat, effective_branch_id, show_cost, today)

    return {
        "source": _serialize_alternative(source, effective_branch_id, show_cost, today),
        "exact_generics": exact_generics,
        "therapeutic_peers": therapeutic_peers[:10],
    }
