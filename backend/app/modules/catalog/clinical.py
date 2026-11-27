"""Clinical Safety Guardrails Engine & Generic Ingredient Normalization.

Provides:
  - Active ingredient & strength normalization (handles salts, multi-ingredient combos)
  - Cart safety checks: duplicate active ingredients, curated high-risk drug-drug
    interactions, customer allergy/chronic condition conflicts, and Rx reminders.
"""
import re
from dataclasses import dataclass
from typing import Iterable, Optional

from app.models import Customer, Medicine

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

_SEVERITY_RANK = {"critical": 0, "warning": 1, "info": 2}


def _clean_single_ingredient(part: str) -> str:
    # Remove parenthetical synonyms/notes like "(Vitamin C)" and percentage/dosage noise.
    s = re.sub(r"\([^)]*\)", " ", (part or "").lower())
    s = re.sub(r"\b\d+(?:\.\d+)?\s*%", " ", s)
    s = re.sub(r"[^a-z0-9\s\-]", " ", s)
    tokens = [t for t in s.split() if t and t not in _PURE_SALT_WORDS]
    if not tokens:
        return ""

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


@dataclass(frozen=True)
class _DdiRule:
    rule_id: str
    severity: str
    group_a: frozenset[str]
    group_b: frozenset[str]
    title_en: str
    title_ar: str
    detail_en: str
    detail_ar: str


_NSAIDS = frozenset({
    "ibuprofen",
    "diclofenac",
    "ketoprofen",
    "naproxen",
    "meloxicam",
    "celecoxib",
    "aspirin",
    "indomethacin",
    "piroxicam",
    "etoricoxib",
    "ketorolac",
    "mefenamic acid",
})

_ACE_ARBS = frozenset({
    "captopril",
    "enalapril",
    "lisinopril",
    "ramipril",
    "perindopril",
    "fosinopril",
    "benazepril",
    "quinapril",
    "losartan",
    "valsartan",
    "candesartan",
    "irbesartan",
    "telmisartan",
    "olmesartan",
})

_FLUOROQUINOLONES = frozenset({
    "ciprofloxacin",
    "levofloxacin",
    "moxifloxacin",
    "ofloxacin",
    "norfloxacin",
})

_SSRIS = frozenset({
    "fluoxetine",
    "sertraline",
    "escitalopram",
    "paroxetine",
    "citalopram",
    "fluvoxamine",
})

_SYSTEMIC_STEROIDS = frozenset({
    "prednisone",
    "prednisolone",
    "dexamethasone",
    "methylprednisolone",
    "hydrocortisone",
    "betamethasone",
})

_DDI_RULES: tuple[_DdiRule, ...] = (
    _DdiRule(
        rule_id="warfarin_bleeding",
        severity="critical",
        group_a=frozenset({"warfarin"}),
        group_b=_NSAIDS | frozenset({"metronidazole"}),
        title_en="Critical Interaction: Warfarin + NSAID / Metronidazole",
        title_ar="تداخل خطير: وارفارين مع مسكن مضاد للالتهاب أو ميترونيدازول",
        detail_en="High risk of severe bleeding and elevated INR. Avoid combination or consult prescriber immediately.",
        detail_ar="خطر مرتفع لحدوث نزيف حاد وارتفاع سيولة الدم (INR). يُمنع الجمع إلا بمراجعة الطبيب المعالج فوراً.",
    ),
    _DdiRule(
        rule_id="pde5_nitrates",
        severity="critical",
        group_a=frozenset({"sildenafil", "tadalafil", "vardenafil", "avanafil"}),
        group_b=frozenset({"nitroglycerin", "isosorbide", "isosorbide mononitrate", "isosorbide dinitrate"}),
        title_en="Critical Interaction: PDE5 Inhibitor + Nitrate",
        title_ar="تداخل خطير: منشط جنسي (PDE5) مع موسع شرايين (نترات)",
        detail_en="Contraindicated: risk of life-threatening hypotension and cardiovascular collapse.",
        detail_ar="تداخل ممنوع طبياً: يسبب هبوطاً حاداً ومهدداً للحياة في ضغط الدم.",
    ),
    _DdiRule(
        rule_id="raas_hyperkalemia",
        severity="warning",
        group_a=_ACE_ARBS,
        group_b=frozenset({"spironolactone", "eplerenone", "potassium", "potassium chloride", "potassium citrate"}),
        title_en="Hyperkalemia Risk: ACEi/ARB + Spironolactone/Potassium",
        title_ar="تحذير: ارتفاع البوتاسيوم (أدوية الضغط مع سبيرونولاكتون/بوتاسيوم)",
        detail_en="Concurrent use may cause dangerous hyperkalemia; monitor serum potassium and renal function.",
        detail_ar="الجمع بينهما قد يرفع نسبة البوتاسيوم بالدم؛ يُنصح بمتابعة البوتاسيوم ووظائف الكلى.",
    ),
    _DdiRule(
        rule_id="macrolide_statin",
        severity="warning",
        group_a=frozenset({"clarithromycin", "erythromycin"}),
        group_b=frozenset({"simvastatin", "atorvastatin", "lovastatin"}),
        title_en="Myopathy Risk: Macrolide + Statin",
        title_ar="تحذير: مضاد حيوي ماكروليد مع خافض كوليسترول (ستاتين)",
        detail_en="CYP3A4 inhibition increases statin levels and risk of myopathy/rhabdomyolysis.",
        detail_ar="يرفع تركيز الستاتين بالدم وقد يسبب آلاماً أو التهاباً في العضلات؛ يُنصح بإيقاف الستاتين مؤقتاً أو اختيار بديل.",
    ),
    _DdiRule(
        rule_id="quinolone_cations",
        severity="warning",
        group_a=_FLUOROQUINOLONES,
        group_b=frozenset({"iron", "calcium", "magnesium", "aluminum", "aluminium", "sucralfate", "antacid", "zinc"}),
        title_en="Absorption Chelation: Fluoroquinolone + Multivalent Cations",
        title_ar="تداخل امتصاص: مضاد حيوي كينولون مع حديد/كالسيوم/مضاد حموضة",
        detail_en="Iron, calcium, magnesium, or antacids markedly reduce antibiotic absorption. Separate doses by 2–4 hours.",
        detail_ar="المعادن ومضادات الحموضة تقلل امتصاص المضاد الحيوي بشكل كبير. يجب الفصل بين الجرعتين بساعتين إلى 4 ساعات.",
    ),
    _DdiRule(
        rule_id="methotrexate_toxicity",
        severity="critical",
        group_a=frozenset({"methotrexate"}),
        group_b=_NSAIDS | frozenset({"trimethoprim", "sulfamethoxazole"}),
        title_en="Critical Toxicity: Methotrexate + NSAID / Co-trimoxazole",
        title_ar="تداخل خطير: ميثوتريكسات مع مسكن NSAID أو سلفا/ترايميثوبريم",
        detail_en="Reduced renal clearance of methotrexate can trigger severe bone marrow suppression and toxicity.",
        detail_ar="يقلل طرح الميثوتريكسات وقد يسبب تسمماً خطيراً ونقصاً حاداً في خلايا الدم.",
    ),
    _DdiRule(
        rule_id="ssri_tramadol",
        severity="critical",
        group_a=_SSRIS,
        group_b=frozenset({"tramadol"}),
        title_en="Critical Interaction: SSRI + Tramadol",
        title_ar="تداخل خطير: مضاد اكتئاب (SSRI) مع ترامادول",
        detail_en="High risk of serotonin syndrome and lowered seizure threshold. Avoid co-administration.",
        detail_ar="خطر مرتفع لمتلازمة السيروتونين والتشنجات. يُنصح بتجنب الجمع واستشارة الطبيب.",
    ),
    _DdiRule(
        rule_id="digoxin_arrhythmia",
        severity="critical",
        group_a=frozenset({"digoxin"}),
        group_b=frozenset({"amiodarone", "verapamil", "diltiazem"}),
        title_en="Critical Toxicity: Digoxin + Amiodarone / Verapamil",
        title_ar="تداخل خطير: ديجوكسين مع أميودارون أو فيراباميل",
        detail_en="Significantly increases digoxin serum levels (toxicity & bradycardia/arrhythmia risk).",
        detail_ar="يرفع مستوى الديجوكسين في الدم بشكل خطير مما قد يسبب تسمماً واضطراباً في نبضات القلب.",
    ),
    _DdiRule(
        rule_id="clopidogrel_ppi",
        severity="warning",
        group_a=frozenset({"clopidogrel"}),
        group_b=frozenset({"omeprazole", "esomeprazole"}),
        title_en="Reduced Efficacy: Clopidogrel + Omeprazole/Esomeprazole",
        title_ar="نقص فاعلية: كلوبيدوجريل مع أوميبرازول/إيزوميبرازول",
        detail_en="CYP2C19 inhibition reduces clopidogrel activation; consider pantoprazole or famotidine instead.",
        detail_ar="يقلل تنشيط الكلوبيدوجريل المضاد للتجلط؛ يُفضل استبداله ببانتوبرازول أو فاموتيدين.",
    ),
    _DdiRule(
        rule_id="metformin_glycemic_dehydration",
        severity="info",
        group_a=frozenset({"metformin"}),
        group_b=_SYSTEMIC_STEROIDS | frozenset({"furosemide", "iohexol", "iopamidol", "iodixanol"}),
        title_en="Clinical Advisory: Metformin Monitoring Required",
        title_ar="تنبيه إكلينيكي: متابعة السكر / الكلى مع ميتفورمين",
        detail_en="Systemic steroids may raise blood glucose; loop diuretics/contrast increase dehydration & lactic acidosis risk.",
        detail_ar="الكورتيزون قد يرفع سكر الدم، ومدرات البول أو الصبغات تستدعي الحذر من الجفاف ووظائف الكلى مع الميتفورمين.",
    ),
)

_ALLERGY_CLASSES: tuple[tuple[tuple[str, ...], frozenset[str], str, str], ...] = (
    (
        ("penicillin", "amoxicillin", "ampicillin", "beta-lactam", "بنسلين", "بنسيلين", "أموكسيسيلين"),
        frozenset({"amoxicillin", "ampicillin", "penicillin", "penicillin v", "penicillin g", "piperacillin", "flucloxacillin", "oxacillin"}),
        "Penicillin Allergy",
        "حساسية البنسلين",
    ),
    (
        ("cephalosporin", "سيفالوسبورين"),
        frozenset({"ceftriaxone", "cefixime", "cefuroxime", "cephalexin", "cefotaxime", "cefazolin", "cefadroxil", "cefdinir", "cefepime"}),
        "Cephalosporin Allergy",
        "حساسية السيفالوسبورين",
    ),
    (
        ("sulfa", "sulfonamide", "سلفا", "سلفوناميد"),
        frozenset({"sulfamethoxazole", "sulfasalazine", "sulfadiazine", "trimethoprim"}),
        "Sulfa Allergy",
        "حساسية السلفا",
    ),
    (
        ("aspirin", "nsaid", "أسبرين", "اسبرين", "مسكن", "مضادات الالتهاب"),
        _NSAIDS,
        "Aspirin / NSAID Allergy",
        "حساسية الأسبرين / المسكنات",
    ),
    (
        ("macrolide", "azithromycin", "erythromycin", "ماكروليد", "أزيثرومايسين"),
        frozenset({"azithromycin", "clarithromycin", "erythromycin"}),
        "Macrolide Allergy",
        "حساسية الماكروليد",
    ),
    (
        ("quinolone", "fluoroquinolone", "ciprofloxacin", "كينولون"),
        _FLUOROQUINOLONES,
        "Fluoroquinolone Allergy",
        "حساسية الكينولون",
    ),
)

_CHRONIC_RULES: tuple[tuple[tuple[str, ...], frozenset[str], str, str, str, str, str], ...] = (
    (
        ("ulcer", "peptic", "gastritis", "قرحة", "المعدة"),
        _NSAIDS | _SYSTEMIC_STEROIDS,
        "warning",
        "Chronic Condition Alert: Peptic Ulcer",
        "تنبيه حالة مزمنة: قرحة المعدة",
        "NSAIDs and systemic steroids can trigger GI irritation or bleeding in patients with ulcer history.",
        "المسكنات ومضادات الالتهاب أو الكورتيزون قد تسبب تهيجاً أو نزيفاً لمرضى قرحة المعدة.",
    ),
    (
        ("asthma", "ربو", "حساسية صدر"),
        _NSAIDS | frozenset({"propranolol", "carvedilol", "nadolol", "timolol"}),
        "warning",
        "Chronic Condition Alert: Asthma",
        "تنبيه حالة مزمنة: الربو",
        "NSAIDs/aspirin or non-selective beta-blockers may provoke bronchospasm in asthmatic patients.",
        "الأسبرين/المسكنات أو حاصرات بيتا غير الانتقائية قد تسبب ضيقاً في الشعب الهوائية لمرضى الربو.",
    ),
    (
        ("kidney", "renal", "ckd", "كلى", "كلوي", "فشل كلوي"),
        _NSAIDS | frozenset({"metformin", "gentamicin", "amikacin", "lithium"}),
        "warning",
        "Chronic Condition Alert: Renal Impairment",
        "تنبيه حالة مزمنة: قصور الكلى",
        "Verify renal dosing or avoid nephrotoxic NSAIDs / metformin in patients with kidney disease.",
        "يرجى مراجعة الجرعة الكلوية وتجنب المسكنات (NSAIDs) أو الميتفورمين حسب كفاءة الكلى.",
    ),
    (
        ("diabetes", "diabetic", "سكر", "السكري"),
        _SYSTEMIC_STEROIDS,
        "warning",
        "Chronic Condition Alert: Diabetes",
        "تنبيه حالة مزمنة: مرض السكري",
        "Systemic corticosteroids can significantly elevate blood glucose levels.",
        "الكورتيزون الجهازي قد يسبب ارتفاعاً ملحوظاً في مستوى سكر الدم.",
    ),
    (
        ("hypertension", "htn", "blood pressure", "ضغط", "الضغط"),
        frozenset({"pseudoephedrine", "phenylephrine", "oxymetazoline", "xylometazoline"}) | _NSAIDS | _SYSTEMIC_STEROIDS,
        "warning",
        "Chronic Condition Alert: Hypertension",
        "تنبيه حالة مزمنة: ارتفاع ضغط الدم",
        "Decongestants (e.g. pseudoephedrine) and NSAIDs can raise blood pressure and blunt antihypertensives.",
        "مضادات الاحتقان (مثل السودوإيفيدرين) والمسكنات قد ترفع ضغط الدم وتقلل فاعلية علاجه.",
    ),
    (
        ("pregnancy", "pregnant", "حمل", "حامل"),
        frozenset({"warfarin", "methotrexate", "isotretinoin", "atorvastatin", "simvastatin"}) | _ACE_ARBS | _FLUOROQUINOLONES | _NSAIDS,
        "critical",
        "Critical Alert: Pregnancy Precaution",
        "تحذير حرج: الحمل",
        "Potential fetal toxicity/teratogenicity. Verify pregnancy safety before dispensing.",
        "خطر محتمل على الجنين؛ يجب مراجعة أمان الدواء أثناء الحمل قبل الصرف.",
    ),
)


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


def check_cart_safety(medicines: list[Medicine], customer: Optional[Customer] = None) -> list[dict]:
    """Run clinical safety checks over cart medicines and optional patient profile."""
    meds = _unique_medicines(medicines)
    if not meds:
        return []

    alerts: list[dict] = []
    med_ings: dict[int, set[str]] = {
        m.id: set(split_ingredients(m.active_ingredient))
        for m in meds
    }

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
        alerts.append({
            "severity": "critical" if is_nti else "warning",
            "code": "duplicate_ingredient",
            "title_en": f"Duplicate Active Ingredient: {ing.title()}",
            "title_ar": f"تكرار المادة الفعالة: {ing}",
            "detail_en": f"Multiple products contain {ing.title()} ({names_en}). Verify total dose to avoid overdose.",
            "detail_ar": f"أكثر من صنف يحتوي على {ing} ({names_ar}). يرجى مراجعة الجرعة الإجمالية لتجنب التسمم.",
            "medicine_ids": [m.id for m in group],
        })

    # 2. Curated drug-drug interactions between distinct medicine pairs
    seen_ddi: set[tuple[str, tuple[int, int]]] = set()
    for i in range(len(meds)):
        for j in range(i + 1, len(meds)):
            m1, m2 = meds[i], meds[j]
            ings1, ings2 = med_ings[m1.id], med_ings[m2.id]
            if not ings1 or not ings2:
                continue
            pair_ids = (min(m1.id, m2.id), max(m1.id, m2.id))
            for rule in _DDI_RULES:
                hit_ab = bool(ings1 & rule.group_a) and bool(ings2 & rule.group_b)
                hit_ba = bool(ings2 & rule.group_a) and bool(ings1 & rule.group_b)
                if not (hit_ab or hit_ba):
                    continue
                key = (rule.rule_id, pair_ids)
                if key in seen_ddi:
                    continue
                seen_ddi.add(key)
                alerts.append({
                    "severity": rule.severity,
                    "code": "drug_interaction",
                    "title_en": rule.title_en,
                    "title_ar": rule.title_ar,
                    "detail_en": f"{_med_label_en(m1)} + {_med_label_en(m2)}: {rule.detail_en}",
                    "detail_ar": f"{_med_label_ar(m1)} + {_med_label_ar(m2)}: {rule.detail_ar}",
                    "medicine_ids": [m1.id, m2.id],
                })

    # 3. Customer allergies & chronic conditions
    if customer is not None:
        allergies_raw = (customer.allergies or "").strip().lower()
        if allergies_raw:
            matched_med_ids_by_class: set[tuple[str, int]] = set()
            for keywords, drug_set, label_en, label_ar in _ALLERGY_CLASSES:
                if any(kw in allergies_raw for kw in keywords):
                    hits = [m for m in meds if med_ings[m.id] & drug_set]
                    if hits:
                        for h in hits:
                            matched_med_ids_by_class.add((label_en, h.id))
                        alerts.append({
                            "severity": "critical",
                            "code": "allergy_conflict",
                            "title_en": f"Allergy Alert: {label_en}",
                            "title_ar": f"تحذير حساسية: {label_ar}",
                            "detail_en": f"Patient profile lists '{customer.allergies}'. Conflicts with: {', '.join(_med_label_en(h) for h in hits)}.",
                            "detail_ar": f"ملف المريض مسجل به حساسية ({customer.allergies}). يتعارض مع: {'، '.join(_med_label_ar(h) for h in hits)}.",
                            "medicine_ids": [h.id for h in hits],
                        })
            # Direct ingredient-name match in allergies text (for unlisted specific allergens)
            tokens = [t.strip() for t in re.split(r"[,;/+&\n]+", allergies_raw) if len(t.strip()) >= 4]
            for tok in tokens:
                norm_tok = _clean_single_ingredient(tok)
                if not norm_tok or len(norm_tok) < 4:
                    continue
                direct_hits = [
                    m for m in meds
                    if any(norm_tok in ing or ing in norm_tok for ing in med_ings[m.id])
                    and not any(mid == m.id for _, mid in matched_med_ids_by_class)
                ]
                if direct_hits:
                    alerts.append({
                        "severity": "critical",
                        "code": "allergy_conflict",
                        "title_en": f"Allergy Alert: {tok.title()}",
                        "title_ar": f"تحذير حساسية: {tok}",
                        "detail_en": f"Patient allergy '{customer.allergies}' matches {', '.join(_med_label_en(h) for h in direct_hits)}.",
                        "detail_ar": f"حساسية المريض ({customer.allergies}) تتطابق مع {'، '.join(_med_label_ar(h) for h in direct_hits)}.",
                        "medicine_ids": [h.id for h in direct_hits],
                    })

        chronic_raw = (customer.chronic_conditions or "").strip().lower()
        if chronic_raw:
            for keywords, drug_set, severity, title_en, title_ar, detail_en, detail_ar in _CHRONIC_RULES:
                if any(kw in chronic_raw for kw in keywords):
                    hits = [m for m in meds if med_ings[m.id] & drug_set]
                    if hits:
                        alerts.append({
                            "severity": severity,
                            "code": "chronic_conflict",
                            "title_en": title_en,
                            "title_ar": title_ar,
                            "detail_en": f"{', '.join(_med_label_en(h) for h in hits)}: {detail_en}",
                            "detail_ar": f"{'، '.join(_med_label_ar(h) for h in hits)}: {detail_ar}",
                            "medicine_ids": [h.id for h in hits],
                        })

    # 4. Prescription required items
    rx_meds = [m for m in meds if bool(m.requires_prescription)]
    if rx_meds:
        alerts.append({
            "severity": "info",
            "code": "rx_required",
            "title_en": "Prescription Required (Rx)",
            "title_ar": "أدوية تتطلب روشتة طبية (Rx)",
            "detail_en": f"Verify valid prescription for: {', '.join(_med_label_en(m) for m in rx_meds)}.",
            "detail_ar": f"يرجى التأكد من وجود روشتة طبية لصرف: {'، '.join(_med_label_ar(m) for m in rx_meds)}.",
            "medicine_ids": [m.id for m in rx_meds],
        })

    alerts.sort(key=lambda a: _SEVERITY_RANK.get(a["severity"], 9))
    return alerts
