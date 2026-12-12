"""Clinical Safety Guardrails: the public surface.

The engine sits in three modules behind this one, so every existing import from here keeps working:

  - ``clinical_normalize.py``: ingredient and strength normalization (salts, combos, dose tokens)
  - ``clinical_alerts.py``: cart safety, meaning duplicate active ingredients, sourced drug-drug
    interactions, look-alike/sound-alike name pairs, allergy and chronic-condition conflicts and
    Rx reminders
  - ``clinical_review.py``: the dataset review document a pharmacist reads before sign-off

The reference data lives in ``clinical_dataset.py`` (every rule cites a source and the whole set
awaits pharmacist sign-off). Alerts are a dispensing aid that prompts a human check, never a
safety guarantee.
"""

from app.modules.catalog.clinical_normalize import (  # noqa: F401  (moved out; these names stay importable here)
    _PURE_SALT_WORDS,
    _CONDITIONAL_SALT_WORDS,
    _DOSE_UNITS,
    _NUMBER_TOKEN,
    _NUMBER_UNIT_TOKEN,
    _strip_dose_tokens,
    _NARROW_THERAPEUTIC_DUPLICATES,
    _clean_single_ingredient,
    split_ingredients,
    normalize_ingredient,
    expand_ingredient_terms,
    ingredient_search_terms,
    normalize_strength
)
from app.modules.catalog.clinical_review import (  # noqa: F401  (moved out; these names stay importable here)
    _review_names,
    _review_cites,
    _review_intro,
    _review_sources,
    _review_ddi,
    _review_lasa,
    _review_allergy,
    _review_chronic,
    _review_changes,
    _review_open_questions,
    _review_signoff,
    render_review_markdown
)
from app.modules.catalog.clinical_alerts import (  # noqa: F401  (moved out; these names stay importable here)
    _LEVEL_RANK,
    _SEVERITY_RANK,
    _NEGATION_PREFIX,
    _alert,
    _allergy_class_alerts,
    _allergy_cross_alerts,
    _allergy_direct_alerts,
    _build_lasa_index,
    _chronic_alerts,
    _distinct_pair_hit,
    _duplicate_ingredient_alerts,
    _interaction_alerts,
    _is_negated,
    _kw_in,
    _lasa_key,
    _med_label_ar,
    _med_label_en,
    _patient_alerts,
    _rx_required_alerts,
    _split_free_text,
    _unique_medicines,
    check_cart_safety,
    dataset_info,
    find_lasa_matches,
    lasa_partner_ingredients,
    tall_man_name
)
