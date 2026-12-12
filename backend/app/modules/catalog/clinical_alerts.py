"""Cart safety: duplicate ingredients, sourced interactions, LASA pairs, allergy and chronic-condition conflicts, Rx reminders."""

import re
from typing import Iterable, Optional

from app.models import Customer, Medicine
from app.modules.catalog import clinical_dataset as ds
from app.modules.catalog.clinical_normalize import (
    _NARROW_THERAPEUTIC_DUPLICATES,
    _clean_single_ingredient,
    split_ingredients,
)


_SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}


_LEVEL_RANK = {lvl: i for i, lvl in enumerate(ds.LEVELS)}


# ---------------------------------------------------------------------------
# Look-alike / sound-alike index
# ---------------------------------------------------------------------------
def _lasa_key(name: str) -> str:
    return _clean_single_ingredient(name)


def _build_lasa_index() -> tuple[dict[str, str], dict[str, set[str]]]:
    tall_man: dict[str, str] = {}
    partners: dict[str, set[str]] = {}
    for a, b in ds.LASA_PAIRS:
        ka, kb = _lasa_key(a), _lasa_key(b)
        tall_man.setdefault(ka, a)
        tall_man.setdefault(kb, b)
        partners.setdefault(ka, set()).add(kb)
        partners.setdefault(kb, set()).add(ka)
    return tall_man, partners

_TALL_MAN, _LASA_PARTNERS = _build_lasa_index()


def tall_man_name(raw: Optional[str]) -> Optional[str]:
    """Tall Man (mixed case) spelling of a generic name from the FDA/ISMP list, or None."""
    for ing in split_ingredients(raw):
        if ing in _TALL_MAN:
            return _TALL_MAN[ing]
    return None


def lasa_partner_ingredients(raw: Optional[str]) -> set[str]:
    """Normalized generic names that the FDA/ISMP lists confuse with ``raw``."""
    out: set[str] = set()
    for ing in split_ingredients(raw):
        out |= _LASA_PARTNERS.get(ing, set())
    return out


def find_lasa_matches(source: Medicine, candidates: Iterable[Medicine]) -> list[Medicine]:
    """Catalog medicines whose active ingredient is a LASA partner of ``source``'s."""
    partners = lasa_partner_ingredients(source.active_ingredient)
    if not partners:
        return []
    return [
        c for c in candidates
        if c is not None and c.id != source.id and partners & set(split_ingredients(c.active_ingredient))
    ]


def dataset_info() -> dict:
    """Version, review status and source list of the clinical dataset (for display and audit)."""
    return {
        "version": ds.DATASET_VERSION,
        "review_status": ds.REVIEW_STATUS,
        # Wording the UI may show next to alerts while the dataset is unreviewed.
        "notice_en": ds.DRAFT_NOTICE_EN if ds.REVIEW_STATUS != "reviewed" else "",
        "notice_ar": ds.DRAFT_NOTICE_AR if ds.REVIEW_STATUS != "reviewed" else "",
        "counts": {
            "interaction_rules": len(ds.DDI_RULES),
            "lasa_pairs": len(ds.LASA_PAIRS),
            "allergy_classes": len(ds.ALLERGY_CLASSES),
            "chronic_rules": len(ds.CHRONIC_RULES),
        },
        "severity_levels": list(ds.LEVELS),
        "sources": [
            {"id": s.source_id, "title": s.title, "publisher": s.publisher, "url": s.url}
            for s in ds.SOURCES.values()
        ],
    }


# ---------------------------------------------------------------------------
# Matching helpers
# ---------------------------------------------------------------------------
def _med_label_en(med: Medicine) -> str:
    return med.name_en or med.brand_name or f"#{med.id}"


def _med_label_ar(med: Medicine) -> str:
    return med.name_ar or med.name_en or f"#{med.id}"


def _unique_medicines(medicines: Iterable[Medicine]) -> list[Medicine]:
    seen: set[int] = set()
    unique: list[Medicine] = []
    for m in medicines:
        if m is not None and m.id not in seen:
            seen.add(m.id)
            unique.append(m)
    return unique


def _kw_in(text: str, keyword: str) -> bool:
    """Keyword match. Latin keywords must start at a word start ('nystatin' is not 'statin')."""
    if keyword.isascii():
        return re.search(r"(?<![a-z0-9])" + re.escape(keyword), text) is not None
    return keyword in text


_NEGATION_PREFIX = re.compile(r"^\s*(no|not|without|never|denies|لا|ليس|بدون|مفيش)(\s|$)")


def _is_negated(token: str) -> bool:
    """'no penicillin allergy', 'NKDA', 'لا حساسية' and similar mean there is nothing to match."""
    return bool(_NEGATION_PREFIX.match(token)) or any(_kw_in(token, neg) for neg in ds.ALLERGY_NEGATIONS)


def _split_free_text(raw: str) -> list[str]:
    return [t.strip() for t in re.split(r"[,;/+&\n]+|،|؛", raw) if t.strip()]


def _distinct_pair_hit(ings1: set[str], ings2: set[str], rule: ds.DdiRule) -> bool:
    """True if one ingredient from each medicine fall into the rule's two groups.

    The two ingredients must differ, so two products of the same drug never trip a rule
    whose groups overlap (the duplicate-ingredient alert already covers that case).
    """
    for a in ings1 & rule.group_a:
        for b in ings2 & rule.group_b:
            if a != b:
                return True
    return False


def _alert(*, level: str, code: str, rule_id: str, title_en: str, title_ar: str,
           detail_en: str, detail_ar: str, medicine_ids: list[int],
           source_ids: Iterable[str] = ()) -> dict:
    return {
        "severity": ds.LEVEL_TO_UI_SEVERITY[level],
        "level": level,
        "code": code,
        "rule_id": rule_id,
        "title_en": title_en,
        "title_ar": title_ar,
        "detail_en": detail_en,
        "detail_ar": detail_ar,
        "medicine_ids": medicine_ids,
        "source_ids": list(source_ids),
        "dataset_version": ds.DATASET_VERSION,
    }


def _duplicate_ingredient_alerts(meds: list[Medicine], med_ings: dict[int, set[str]]) -> list[dict]:
    """One alert per active ingredient that two or more distinct products in the cart share."""
    alerts: list[dict] = []
    # 1. Duplicate active ingredients across 2+ distinct medicines
    by_ing: dict[str, list[Medicine]] = {}
    for m in meds:
        for ing in sorted(med_ings[m.id]):
            by_ing.setdefault(ing, []).append(m)

    for ing, group in by_ing.items():
        if len(group) < 2:
            continue
        is_nti = ing in _NARROW_THERAPEUTIC_DUPLICATES
        names_en = ", ".join(_med_label_en(m) for m in group)
        names_ar = "، ".join(_med_label_ar(m) for m in group)
        alerts.append(_alert(
            level="major" if is_nti else "moderate",
            code="duplicate_ingredient",
            rule_id="duplicate_ingredient",
            title_en=f"Duplicate Active Ingredient: {ing.title()}",
            title_ar=f"تكرار المادة الفعالة: {ing}",
            detail_en=f"Multiple products contain {ing.title()} ({names_en}). Verify total dose to avoid overdose.",
            detail_ar=f"أكثر من صنف يحتوي على {ing} ({names_ar}). يرجى مراجعة الجرعة الإجمالية لتجنب التسمم.",
            medicine_ids=[m.id for m in group],
        ))

    return alerts


def _interaction_alerts(meds: list[Medicine], med_ings: dict[int, set[str]]) -> list[dict]:
    """Sourced drug-drug interactions and look-alike/sound-alike pairs, one alert per rule and medicine pair."""
    alerts: list[dict] = []
    # 2. Sourced drug-drug interactions and LASA pairs between distinct medicine pairs
    seen_pairs: set[tuple[str, tuple[int, int]]] = set()
    for i in range(len(meds)):
        for j in range(i + 1, len(meds)):
            m1, m2 = meds[i], meds[j]
            ings1, ings2 = med_ings[m1.id], med_ings[m2.id]
            if not ings1 or not ings2:
                continue
            pair_ids = (min(m1.id, m2.id), max(m1.id, m2.id))
            for rule in ds.DDI_RULES:
                if not (_distinct_pair_hit(ings1, ings2, rule) or _distinct_pair_hit(ings2, ings1, rule)):
                    continue
                key = (rule.rule_id, pair_ids)
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)
                alerts.append(_alert(
                    level=rule.level,
                    code="drug_interaction",
                    rule_id=rule.rule_id,
                    title_en=rule.title_en,
                    title_ar=rule.title_ar,
                    detail_en=f"{_med_label_en(m1)} + {_med_label_en(m2)}: {rule.detail_en}",
                    detail_ar=f"{_med_label_ar(m1)} + {_med_label_ar(m2)}: {rule.detail_ar}",
                    medicine_ids=[m1.id, m2.id],
                    source_ids=rule.source_ids,
                ))

            lasa_hits = sorted(
                (a, b) for a in ings1 for b in ings2 if b in _LASA_PARTNERS.get(a, ())
            )
            if lasa_hits:
                a, b = lasa_hits[0]
                name_a = _TALL_MAN.get(a, a)
                name_b = _TALL_MAN.get(b, b)
                alerts.append(_alert(
                    level="minor",
                    code="lasa_pair",
                    rule_id="lasa_pair",
                    title_en=f"Look-Alike / Sound-Alike Names: {name_a} and {name_b}",
                    title_ar=f"تشابه في الاسم أو النطق: {name_a} و{name_b}",
                    detail_en=f"{_med_label_en(m1)} and {_med_label_en(m2)} contain names that are often confused. Confirm each product is the one prescribed.",
                    detail_ar=f"{_med_label_ar(m1)} و{_med_label_ar(m2)} بينهما تشابه في اسم المادة الفعالة يسبب لبساً. تأكد أن كل صنف هو المطلوب في الروشتة.",
                    medicine_ids=[m1.id, m2.id],
                    source_ids=ds.LASA_SOURCE_IDS,
                ))

    return alerts


def _patient_alerts(meds: list[Medicine], med_ings: dict[int, set[str]], customer: Optional[Customer]) -> list[dict]:
    """What the patient's own profile flags: allergies, cross-reactivity and chronic conditions."""
    if customer is None:
        return []
    alerts: list[dict] = []
    # 3. Customer allergies & chronic conditions
    allergy_tokens = [t for t in _split_free_text((customer.allergies or "").lower()) if not _is_negated(t)]
    if allergy_tokens:
        allergies_raw = " ".join(allergy_tokens)
        shown_allergies = ", ".join(allergy_tokens)
        matched_med_ids: set[int] = set()
        alerts += _allergy_class_alerts(meds, med_ings, allergies_raw, shown_allergies, matched_med_ids)
        alerts += _allergy_cross_alerts(meds, med_ings, allergies_raw)
        alerts += _allergy_direct_alerts(meds, med_ings, allergy_tokens, shown_allergies, matched_med_ids)
    chronic_raw = (customer.chronic_conditions or "").strip().lower()
    if chronic_raw:
        alerts += _chronic_alerts(meds, med_ings, chronic_raw)
    return alerts


def _allergy_class_alerts(meds: list[Medicine], med_ings: dict[int, set[str]], allergies_raw: str,
                          shown_allergies: str, matched_med_ids: set[int]) -> list[dict]:
    """One alert per allergen class the profile names that a cart medicine falls into.

    The medicine ids it flags are added to `matched_med_ids`, so the direct-name pass below
    does not repeat them.
    """
    alerts: list[dict] = []
    for cls in ds.ALLERGY_CLASSES:
        if any(_kw_in(allergies_raw, kw) for kw in cls.keywords):
            hits = [m for m in meds if med_ings[m.id] & cls.drugs]
            if hits:
                matched_med_ids.update(h.id for h in hits)
                alerts.append(_alert(
                    level="major",
                    code="allergy_conflict",
                    rule_id=f"allergy_{cls.class_id}",
                    title_en=f"Allergy Alert: {cls.label_en}",
                    title_ar=f"تحذير حساسية: {cls.label_ar}",
                    detail_en=f"Patient profile lists '{shown_allergies}'. Conflicts with: {', '.join(_med_label_en(h) for h in hits)}.",
                    detail_ar=f"ملف المريض مسجل به حساسية ({shown_allergies}). يتعارض مع: {'، '.join(_med_label_ar(h) for h in hits)}.",
                    medicine_ids=[h.id for h in hits],
                    source_ids=cls.source_ids,
                ))
    return alerts


def _allergy_cross_alerts(meds: list[Medicine], med_ings: dict[int, set[str]], allergies_raw: str) -> list[dict]:
    """The cross-reactivity rules the profile's allergies trigger."""
    alerts: list[dict] = []
    for cross in ds.ALLERGY_CROSS_RULES:
        if any(_kw_in(allergies_raw, kw) for kw in cross.keywords):
            hits = [m for m in meds if med_ings[m.id] & cross.drugs]
            if hits:
                alerts.append(_alert(
                    level=cross.level,
                    code="allergy_cross_reactivity",
                    rule_id=cross.rule_id,
                    title_en=cross.title_en,
                    title_ar=cross.title_ar,
                    detail_en=f"{', '.join(_med_label_en(h) for h in hits)}: {cross.detail_en}",
                    detail_ar=f"{'، '.join(_med_label_ar(h) for h in hits)}: {cross.detail_ar}",
                    medicine_ids=[h.id for h in hits],
                    source_ids=cross.source_ids,
                ))
    return alerts


def _allergy_direct_alerts(meds: list[Medicine], med_ings: dict[int, set[str]], allergy_tokens: list[str],
                           shown_allergies: str, matched_med_ids: set[int]) -> list[dict]:
    """A direct ingredient-name match in the allergy text, for allergens no class covers.

    Medicines already flagged by a class are skipped, so one product is not named twice for the
    same allergy.
    """
    alerts: list[dict] = []
    for tok in (t for t in allergy_tokens if len(t) >= 4):
        norm_tok = _clean_single_ingredient(tok)
        if not norm_tok or len(norm_tok) < 4:
            continue
        direct_hits = [
            m for m in meds
            if m.id not in matched_med_ids
            and any(len(ing) >= 4 and (norm_tok in ing or ing in norm_tok) for ing in med_ings[m.id])
        ]
        if direct_hits:
            alerts.append(_alert(
                level="major",
                code="allergy_conflict",
                rule_id="allergy_direct_match",
                title_en=f"Allergy Alert: {tok.title()}",
                title_ar=f"تحذير حساسية: {tok}",
                detail_en=f"Patient allergy '{shown_allergies}' matches {', '.join(_med_label_en(h) for h in direct_hits)}.",
                detail_ar=f"حساسية المريض ({shown_allergies}) تتطابق مع {'، '.join(_med_label_ar(h) for h in direct_hits)}.",
                medicine_ids=[h.id for h in direct_hits],
            ))
    return alerts


def _chronic_alerts(meds: list[Medicine], med_ings: dict[int, set[str]], chronic_raw: str) -> list[dict]:
    """One alert per chronic-condition rule the profile's conditions trigger."""
    alerts: list[dict] = []
    for rule in ds.CHRONIC_RULES:
        if any(_kw_in(chronic_raw, kw) for kw in rule.keywords):
            hits = [m for m in meds if med_ings[m.id] & rule.drugs]
            if hits:
                alerts.append(_alert(
                    level=rule.level,
                    code="chronic_conflict",
                    rule_id=f"chronic_{rule.rule_id}",
                    title_en=rule.title_en,
                    title_ar=rule.title_ar,
                    detail_en=f"{', '.join(_med_label_en(h) for h in hits)}: {rule.detail_en}",
                    detail_ar=f"{'، '.join(_med_label_ar(h) for h in hits)}: {rule.detail_ar}",
                    medicine_ids=[h.id for h in hits],
                    source_ids=rule.source_ids,
                ))
    return alerts


def _rx_required_alerts(meds: list[Medicine]) -> list[dict]:
    """One alert naming the prescription-only products in the cart."""
    alerts: list[dict] = []
    # 4. Prescription required items
    rx_meds = [m for m in meds if bool(m.requires_prescription)]
    if rx_meds:
        alerts.append(_alert(
            level="minor",
            code="rx_required",
            rule_id="rx_required",
            title_en="Prescription Required (Rx)",
            title_ar="أدوية تتطلب روشتة طبية (Rx)",
            detail_en=f"Verify valid prescription for: {', '.join(_med_label_en(m) for m in rx_meds)}.",
            detail_ar=f"يرجى التأكد من وجود روشتة طبية لصرف: {'، '.join(_med_label_ar(m) for m in rx_meds)}.",
            medicine_ids=[m.id for m in rx_meds],
        ))

    return alerts


def check_cart_safety(medicines: list[Medicine], customer: Optional[Customer] = None) -> list[dict]:
    """Run clinical safety checks over cart medicines and optional patient profile."""
    meds = _unique_medicines(medicines)
    if not meds:
        return []

    med_ings: dict[int, set[str]] = {
        m.id: set(split_ingredients(m.active_ingredient))
        for m in meds
    }

    alerts: list[dict] = []
    alerts += _duplicate_ingredient_alerts(meds, med_ings)
    alerts += _interaction_alerts(meds, med_ings)
    alerts += _patient_alerts(meds, med_ings, customer)
    alerts += _rx_required_alerts(meds)
    alerts.sort(key=lambda a: (_SEVERITY_RANK.get(a["severity"], 9), _LEVEL_RANK.get(a["level"], 9)))
    return alerts
