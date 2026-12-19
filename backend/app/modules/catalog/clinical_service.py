"""Clinical intelligence service: alternatives/generics, safety checks, LASA pairs and GS1 lookups.

Every query and rule behind the clinical API routes lives here; the router keeps the HTTP layer.
"""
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
from app.modules.catalog.clinical_alternatives import (  # noqa: F401  (moved out; these names stay importable here)
    _http,
    _resolve_branch_id,
    _serialize_alternative,
    medicine_alternatives
)

def check_safety(db: Session, payload, current_user: User) -> dict:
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

def acknowledge(db: Session, payload, current_user: User) -> dict:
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

def dataset(current_user: User) -> dict:
    """Version, review status and cited sources of the clinical reference data."""
    del current_user  # authenticated & role-checked via dependency
    return dataset_info()

def lasa_matches(db: Session, medicine_id: int, current_user: User) -> dict:
    """Active catalog medicines whose generic name is confusable with this medicine's (FDA/ISMP list)."""
    del current_user  # authenticated & role-checked via dependency
    source = db.query(Medicine).filter(Medicine.id == medicine_id).first()
    if not source:
        raise _http(404, "Medicine not found.")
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

def parse_gs1(db: Session, code: str, branch_id: Optional[int], current_user: User) -> dict:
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
