"""Which of the shop's items are sold VAT-free, and who decided (#1683).

Every item starts at the shop rate, so a shop that never opens this screen is taxed exactly as before. The owner
classifies the ones that are not: an exempt medicine, a zero-rated line, or his own call when the item fits neither.
One item per decision on purpose - the count of items still unclassified is the point of the screen, and a bulk
"mark everything exempt" would make that count, and the VAT return behind it, meaningless.

The list is a hint list, not a ruling: an item shows up because it carries an exempt medicine code, a prescription
requirement or a medicine category, and it leaves the list when a person has said what it is.
"""
from datetime import timedelta
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.core import clock
from app.core.errors import ApiError
from app.core.security import log_audit
from app.models import Medicine, Sale, SaleItem, User

TREATMENTS = ("shop", "exempt", "zero")
# A closed set: an auditor reads one of these words, never free text. `owner_manual` is the honest "I decided".
REASONS = {
    "shop": ("shop_default",),
    "exempt": ("vat_exempt_medicine", "owner_manual"),
    "zero": ("zero_rated_export", "owner_manual"),
}
REASON_LABELS = {
    "shop_default": "the shop rate",
    "vat_exempt_medicine": "a VAT-exempt medicine",
    "zero_rated_export": "zero-rated",
    "owner_manual": "the owner's own call",
}
# EGS tax codes of the medicine group: a hint, not a ruling.
EXEMPT_EGS_PREFIX = "EG-100"
# The built-in medicine categories. Free-text categories outside this list still count when they carry a medicine
# code or a prescription flag; the owner sees the row either way and decides.
MEDICINE_CATEGORIES = ("Analgesics", "Antibiotics", "Cardiovascular", "Diabetes", "Gastrointestinal", "Respiratory",
                       "Anticoagulants", "Cold & Flu", "Vitamins", "Allergy", "Topical", "First Aid")
DEFAULT_WINDOW_DAYS = 90
CANDIDATE_LIMIT = 100


def _looks_exempt(medicine: Medicine) -> list:
    """Why an item is on the review list. Empty means it is not a candidate at all."""
    hints = []
    code = (medicine.egs_tax_code or "").strip().upper()
    if code.startswith(EXEMPT_EGS_PREFIX):
        hints.append("medicine_group_code")
    if getattr(medicine, "requires_prescription", False):
        hints.append("prescription")
    if (medicine.category or "").strip() in MEDICINE_CATEGORIES:
        hints.append("medicine_category")
    return hints


def _candidate_filter():
    """The catalogue predicate behind the list and its count, so the two can never disagree."""
    return or_(Medicine.egs_tax_code.ilike(f"{EXEMPT_EGS_PREFIX}%"),
               Medicine.requires_prescription.is_(True),
               Medicine.category.in_(MEDICINE_CATEGORIES))


def _sold_subquery(db: Session, lo):
    return (db.query(SaleItem.medicine_id.label("medicine_id"),
                     func.count(SaleItem.id).label("lines"),
                     func.coalesce(func.sum(SaleItem.line_total), 0).label("turnover"))
            .join(Sale, Sale.id == SaleItem.sale_id)
            .filter(Sale.status == "completed", Sale.created_at >= lo)
            .group_by(SaleItem.medicine_id)
            .subquery())


def review(db: Session, days: int = DEFAULT_WINDOW_DAYS, branch_id: Optional[int] = None) -> dict:
    """The owner's screen: the items that look exempt and are still at the shop rate, what they sold for, and the
    figures the VAT report shows for the same window.

    The owner-manual numbers come from `reports_service.vat_report` itself rather than a second query, so a
    classification shows up on both screens at once and the two cannot drift apart.
    """
    from app.modules.analytics import reports_service  # local: analytics imports the catalogue, not the other way

    days = max(1, min(int(days or DEFAULT_WINDOW_DAYS), 365))
    lo = clock.now() - timedelta(days=days)
    sold = _sold_subquery(db, lo)
    rows = (db.query(Medicine, sold.c.lines, sold.c.turnover)
            .outerjoin(sold, sold.c.medicine_id == Medicine.id)
            .filter(Medicine.is_active.is_(True), Medicine.tax_treatment == "shop", _candidate_filter())
            .order_by(func.coalesce(sold.c.turnover, 0).desc(), Medicine.name_en.asc())
            .limit(CANDIDATE_LIMIT).all())
    candidates = []
    for medicine, lines, turnover in rows:
        hints = _looks_exempt(medicine)
        if not hints:
            continue
        candidates.append({"id": medicine.id, "name_en": medicine.name_en, "name_ar": medicine.name_ar,
                           "barcode": medicine.barcode, "category": medicine.category,
                           "egs_tax_code": medicine.egs_tax_code, "hints": hints,
                           "sold_lines": int(lines or 0), "turnover": float(turnover or 0)})
    unclassified = (db.query(func.count(Medicine.id))
                    .filter(Medicine.is_active.is_(True), Medicine.tax_treatment == "shop", _candidate_filter())
                    .scalar())
    report = reports_service.vat_report(branch_id=branch_id, date_from=(clock.today() - timedelta(days=days - 1)),
                                        date_to=clock.today(), db=db, current_user=None)
    return {"window": report["period"],
            "unclassified": int(unclassified or 0),
            "candidates": candidates,
            "owner_manual": report["owner_manual"],
            "classified": {"exempt": _count_treatment(db, "exempt"), "zero": _count_treatment(db, "zero")}}


def _count_treatment(db: Session, treatment: str) -> int:
    return int((db.query(func.count(Medicine.id))
                .filter(Medicine.is_active.is_(True), Medicine.tax_treatment == treatment).scalar()) or 0)


def set_treatment(db: Session, user: User, medicine_id: int, treatment: str, reason_code: str,
                  note: str = "") -> dict:
    """One item, one decision, one audit line. Setting an item back to the shop rate is the same action as any other
    - the way back is a classification, not a delete."""
    if treatment not in TREATMENTS:
        raise ApiError(422, "tax_treatment_invalid",
                       f"VAT treatment must be one of {', '.join(TREATMENTS)}; got {treatment!r}.")
    if reason_code not in REASONS[treatment]:
        allowed = ", ".join(REASONS[treatment])
        raise ApiError(422, "tax_reason_code_invalid",
                       f"{reason_code!r} is not a reason for {treatment}; use one of {allowed}.")
    medicine = db.get(Medicine, medicine_id)
    if medicine is None:
        raise ApiError(404, "medicine_not_found", f"No medicine with id {medicine_id}.")
    note = (note or "").strip()[:200]
    before = (medicine.tax_treatment, medicine.tax_reason_code, medicine.tax_note or "")
    if before == (treatment, reason_code, note):
        # The same values again is a no-op only if nobody was asking: an item carrying the exempt default and the
        # review flag is being confirmed here, and confirming it has to clear the flag or the counter never falls.
        if medicine.tax_review_needed:
            medicine.tax_review_needed = False
            log_audit(db, "MEDICINE_VAT_TREATMENT_CONFIRMED", "medicine", str(medicine.id),
                      f"{medicine.name_en}: VAT {treatment} ({reason_code}) confirmed as created", user=user)
            db.commit()
            db.refresh(medicine)
        return _summary(medicine)
    medicine.tax_treatment = treatment
    medicine.tax_reason_code = reason_code
    medicine.tax_note = note
    medicine.tax_review_needed = False  # someone has now looked at it, which is what the flag was asking for
    log_audit(db, "MEDICINE_VAT_TREATMENT_SET", "medicine", str(medicine.id),
              f"{medicine.name_en}: VAT {before[0]} ({before[1]}) -> {treatment} ({reason_code})"
              + (f" - {note}" if note else ""), user=user)
    db.commit()
    db.refresh(medicine)
    return _summary(medicine)


def _summary(medicine: Medicine) -> dict:
    return {"id": medicine.id, "name_en": medicine.name_en, "name_ar": medicine.name_ar,
            "tax_treatment": medicine.tax_treatment, "tax_reason_code": medicine.tax_reason_code,
            "tax_note": medicine.tax_note or "", "reason_label": REASON_LABELS.get(medicine.tax_reason_code, ""),
            "tax_review_needed": bool(medicine.tax_review_needed)}
