"""Ingredient and strength normalization: salts, combos and dose tokens."""

import re
from typing import Iterable, Optional



# Pure salt/hydration words that never act as standalone clinical entities.
_PURE_SALT_WORDS = frozenset({
    "hydrochloride",
    "dihydrochloride",
    "hcl",
    "maleate",
    "fumarate",
    "tartrate",
    "besylate",
    "besilate",
    "mesylate",
    "succinate",
    "acetate",
    "nitrate",
    "bromide",
    "diethylamine",
    "monohydrate",
    "dihydrate",
    "trihydrate",
    "anhydrous",
    "disodium",
    "dipotassium",
    "tromethamine",
    "valerate",
    "propionate",
    "palmitate",
    "stearate",
    "gluconate",
    "lactate",
    "tosylate",
    "pamoate",
    "benzoate",
    "hyclate",
    "hydrobromide",
    "mesilate",
    "napsylate",
    "edisylate",
    "bitartrate",
    "furoate",
    "axetil",
    "medoxomil",
    "cilexetil",
    "proxetil",
    "hemihydrate",
    "sesquihydrate",
    "hexahydrate",
    "trometamol",
    "embonate",
    "dipropionate",
    "camsylate",
    "decanoate",
    "enanthate",
    "cypionate",
})


# Conditional salt/counter-ion words: strip ONLY when another non-salt drug token exists
# (so "Diclofenac Potassium" -> "diclofenac", "Atorvastatin Calcium" -> "atorvastatin",
# while "Calcium Carbonate" retains "calcium" and "Potassium Chloride" retains "potassium").
_CONDITIONAL_SALT_WORDS = frozenset({
    "sodium",
    "potassium",
    "calcium",
    "magnesium",
    "sulfate",
    "sulphate",
    "chloride",
    "citrate",
    "phosphate",
    "carbonate",
    "oxide",
    "hydroxide",
})


# Dose words never name an ingredient: "Paracetamol 500 mg" and "Paracetamol 500mg" are the same generic.
# Without this a catalogue row that carries its dose in the ingredient field normalizes to its own ingredient
# name, and every rule keyed on the bare name (duplicate, interaction, allergy, chronic, LASA) misses it silently.
_DOSE_UNITS = frozenset({
    "mg", "mcg", "g", "gm", "kg", "ml", "l", "iu", "u", "units", "unit", "meq", "mmol",
    "tab", "tabs", "tablet", "tablets", "cap", "caps", "capsule", "capsules",
    "drop", "drops", "patch", "patches", "supp", "suppository", "sachet", "sachets",
    "dose", "doses", "puff", "puffs", "spray", "sprays",
})


_NUMBER_TOKEN = re.compile(r"^\d+(?:\.\d+)?$")


_NUMBER_UNIT_TOKEN = re.compile(r"^\d+(?:\.\d+)?(?:mg|mcg|g|gm|kg|ml|iu|meq|mmol|units?|tabs?|caps?)$")


def _strip_dose_tokens(tokens: list[str]) -> list[str]:
    """Drop dose words from a tokenized ingredient name, keeping words that belong to a name.

    A unit counts as a dose only right after a number or another unit, so "Penicillin G" keeps its G while
    "Paracetamol 500 mg" and "Insulin 100 IU/mL" lose theirs.
    """
    out: list[str] = []
    for i, token in enumerate(tokens):
        previous = tokens[i - 1] if i > 0 else None
        if _NUMBER_UNIT_TOKEN.match(token):  # "500mg"
            continue
        if _NUMBER_TOKEN.match(token):
            following = tokens[i + 1] if i + 1 < len(tokens) else None
            if following is not None and following in _DOSE_UNITS:
                continue
            # a multi-digit number ending the name is a dose ("Paracetamol 500"); a single digit is a name ("Omega 3")
            if following is None and len(token.replace(".", "")) >= 2:
                continue
            out.append(token)
            continue
        if token in _DOSE_UNITS and previous is not None and (_NUMBER_TOKEN.match(previous) or previous in _DOSE_UNITS):
            continue
        out.append(token)
    return out


_SYNONYMS: dict[str, str] = {
    "acetaminophen": "paracetamol",
    "clavulanate": "clavulanic acid",
    "acetylsalicylic acid": "aspirin",
    "albuterol": "salbutamol",
    "glyceryl trinitrate": "nitroglycerin",
    "co-trimoxazole": "trimethoprim sulfamethoxazole",
    "cotrimoxazole": "trimethoprim sulfamethoxazole",
    "ferrous": "iron",
    "ascorbic acid": "vitamin c",
    # Egyptian/BAN names mapped to the canonical name the dataset uses.
    "rifampin": "rifampicin",
    "frusemide": "furosemide",
    "glyburide": "glibenclamide",
    "adrenaline": "epinephrine",
    "noradrenaline": "norepinephrine",
    "lignocaine": "lidocaine",
    "ethinyl estradiol": "ethinylestradiol",
    "ethinyl oestradiol": "ethinylestradiol",
    "divalproex": "valproic acid",
    "valproate": "valproic acid",
    "ciclosporin": "cyclosporine",
    "cyclosporin": "cyclosporine",
    "levothyroxin": "levothyroxine",
}


_NARROW_THERAPEUTIC_DUPLICATES = frozenset({
    "warfarin",
    "digoxin",
    "paracetamol",
    "lithium",
    "theophylline",
    "phenytoin",
    "carbamazepine",
    "methotrexate",
    "enoxaparin",
    "insulin",
    "insulin glargine",
    "insulin lispro",
    "insulin aspart",
    "insulin detemir",
})


def _clean_single_ingredient(part: str) -> str:
    # Remove parenthetical synonyms/notes like "(Vitamin C)" and percentage/dosage noise.
    s = re.sub(r"\([^)]*\)", " ", (part or "").lower())
    s = re.sub(r"\b\d+(?:\.\d+)?\s*%", " ", s)
    s = re.sub(r"[^a-z0-9\s\-]", " ", s)
    tokens = [t for t in s.split() if t and t not in _PURE_SALT_WORDS]
    if not tokens:
        return ""
    tokens = _strip_dose_tokens(tokens)
    if not tokens or (len(tokens) == 1 and tokens[0] in _DOSE_UNITS):
        return ""  # "IU/mL" splits into "IU" and "mL": a part that is only a unit names no ingredient

    non_conditional = [t for t in tokens if t not in _CONDITIONAL_SALT_WORDS]
    if non_conditional:
        # E.g. "diclofenac potassium" -> ["diclofenac"], "ferrous sulfate" -> ["ferrous"]
        tokens = non_conditional
    else:
        # E.g. "calcium carbonate" -> keep the leading cation ("calcium")
        tokens = [tokens[0]]

    joined = " ".join(tokens).strip()
    return _SYNONYMS.get(joined, joined)


def split_ingredients(raw: Optional[str]) -> list[str]:
    """Split a raw active_ingredient string into deduplicated normalized ingredient names."""
    if not raw or not raw.strip():
        return []
    parts = re.split(r"\s*(?:\+|/|&|,|;|\band\b|\bwith\b)\s*", raw, flags=re.IGNORECASE)
    out: list[str] = []
    for p in parts:
        norm = _clean_single_ingredient(p)
        if not norm:
            continue
        # Handle co-trimoxazole synonym expanding into two ingredients
        if norm == "trimethoprim sulfamethoxazole":
            for sub in ("trimethoprim", "sulfamethoxazole"):
                if sub not in out:
                    out.append(sub)
        elif norm not in out:
            out.append(norm)
    return out


def normalize_ingredient(raw: Optional[str]) -> str:
    """Canonical sorted representation for exact-generic matching (handles combo order)."""
    parts = sorted(split_ingredients(raw))
    return " + ".join(parts)


_CANONICAL_TO_ALIASES: dict[str, set[str]] = {}
for _alias, _canon in _SYNONYMS.items():
    for _part in _canon.split():
        pass
    _CANONICAL_TO_ALIASES.setdefault(_canon, set()).add(_alias)
    if _canon == "trimethoprim sulfamethoxazole":
        for _sub in ("trimethoprim", "sulfamethoxazole"):
            _CANONICAL_TO_ALIASES.setdefault(_sub, set()).add(_alias)


def expand_ingredient_terms(ingredients: Iterable[str]) -> set[str]:
    """Expand canonical ingredient names to include known synonyms for SQL LIKE pre-filtering."""
    terms: set[str] = set()
    for ing in ingredients:
        if not ing:
            continue
        terms.add(ing)
        terms.update(_CANONICAL_TO_ALIASES.get(ing, ()))
    return terms


def ingredient_search_terms(raw: Optional[str]) -> set[str]:
    """SQL search terms covering every active ingredient in ``raw`` plus known aliases."""
    return expand_ingredient_terms(split_ingredients(raw))


def normalize_strength(raw: Optional[str]) -> str:
    """Normalize dosage strength strings so '1 g', '1gm', and '1000 mg' compare uniformly."""
    s = (raw or "").lower().strip()
    if not s:
        return ""
    s = re.sub(r"\s+", "", s)
    s = s.replace("gm", "g")
    # Normalize single-value grams like "1g" or "0.5g" to milligrams ("1000mg", "500mg").
    m = re.fullmatch(r"(\d+(?:\.\d+)?)g", s)
    if m:
        mg = float(m.group(1)) * 1000.0
        return f"{int(mg) if mg.is_integer() else mg:g}mg"
    return s
