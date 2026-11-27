"""Clinical reference dataset for the PharmaCore safety engine (data only, no logic).

Everything the engine in ``clinical.py`` knows about drug groups, interactions,
look-alike/sound-alike (LASA) names, allergy classes and chronic-condition rules
lives here, each entry tied to a source in ``SOURCES``.

Status: DRAFT, NOT YET SIGNED OFF BY A LICENSED PHARMACIST. See
``docs/product/clinical-dataset-review.md``. The dataset is a dispensing aid that
prompts a human check. It is not a substitute for professional judgement and the
UI must not describe it as a safety guarantee.

Severity model (one scale, mapped to the three UI levels the POS already uses):

    contraindicated -> "critical"   do not dispense together without prescriber contact
    major           -> "critical"   serious harm possible, act before dispensing
    moderate        -> "warning"    monitor, adjust dose or separate doses
    minor           -> "info"       awareness only
"""
from dataclasses import dataclass

DATASET_VERSION = "2026.11-draft.1"
REVIEW_STATUS = "pending_pharmacist_review"

DRAFT_NOTICE_EN = (
    "Clinical alerts are a draft aid and have not yet been reviewed by a licensed pharmacist. "
    "They prompt a check and do not replace professional judgement."
)
DRAFT_NOTICE_AR = (
    "تنبيهات السلامة الدوائية مسودة مساعدة ولم تُراجع بعد من صيدلي مرخّص. "
    "هي تدعو للتحقق ولا تغني عن تقدير الصيدلي."
)

LEVELS: tuple[str, ...] = ("contraindicated", "major", "moderate", "minor")
LEVEL_TO_UI_SEVERITY: dict[str, str] = {
    "contraindicated": "critical",
    "major": "critical",
    "moderate": "warning",
    "minor": "info",
}


@dataclass(frozen=True)
class Source:
    source_id: str
    title: str
    publisher: str
    url: str


def _s(source_id: str, title: str, publisher: str, url: str) -> tuple[str, Source]:
    return source_id, Source(source_id, title, publisher, url)


# Every URL below was opened or returned by a live search on 2026-11-27.
# "label" sources are FDA-approved US prescribing information; the pharmacist
# should confirm against the Egyptian (EDA) leaflet of the product actually sold.
SOURCES: dict[str, Source] = dict([
    _s("FDA_CYP_TABLE", "Drug Development and Drug Interactions: Table of Substrates, Inhibitors and Inducers", "US FDA",
       "https://www.fda.gov/drugs/drug-interactions-labeling/drug-development-and-drug-interactions-table-substrates-inhibitors-and-inducers"),
    _s("FLOCKHART", "Drug Interaction Flockhart Table (CYP450)", "Indiana University School of Medicine",
       "https://drug-interactions.medicine.iu.edu/"),
    _s("CREDIBLEMEDS", "CredibleMeds QTdrugs list (known risk of torsades de pointes)", "CredibleMeds / AZCERT",
       "https://crediblemeds.org/"),
    _s("ISMP_TALLMAN", "FDA and ISMP Lists of Look-Alike Drug Names with Recommended Tall Man (Mixed Case) Letters, 2023", "ISMP",
       "https://www.ismp.org/system/files/resources/2023-01/ISMP_Tallman_Letters_012523_MS5087%20%282%29.pdf"),
    _s("FDA_NAME_DIFF", "FDA Name Differentiation Project", "US FDA",
       "https://www.fda.gov/drugs/medication-errors-related-cder-regulated-drug-products/fda-name-differentiation-project"),
    _s("LBL_WARFARIN", "Coumadin (warfarin) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2017/009218s118lbl.pdf"),
    _s("LBL_SIMVASTATIN", "Zocor (simvastatin) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2023/019766s104lbl.pdf"),
    _s("LBL_ATORVASTATIN", "Lipitor (atorvastatin) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/020702s081lbl.pdf"),
    _s("LBL_COLCHICINE", "Colchicine prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2023/204820Orig1s004lbl.pdf"),
    _s("LBL_LITHIUM", "Lithobid (lithium carbonate) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2020/018027s067lbl.pdf"),
    _s("LBL_SILDENAFIL", "Viagra (sildenafil) prescribing information", "DailyMed (NLM)",
       "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=d905dc8d-917f-4ea3-a4ee-a1ecf6967d4e"),
    _s("LBL_CLOPIDOGREL", "Clopidogrel tablets prescribing information", "DailyMed (NLM)",
       "https://www.dailymed.nlm.nih.gov/dailymed/fda/fdaDrugXsl.cfm?setid=1447a095-c663-4f05-91d4-f09bfc0c3d42&type=display"),
    _s("FDA_CLOPIDOGREL_PPI", "Public Health Advisory: Clopidogrel and omeprazole interaction (archived)", "US FDA",
       "https://web.archive.org/web/20091229162205/https:/www.fda.gov/Drugs/DrugSafety/PublicHealthAdvisories/ucm190825.htm"),
    _s("LBL_TIZANIDINE", "Zanaflex (tizanidine) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/020397s028lbl.pdf"),
    _s("LBL_LEVOTHYROXINE", "Synthroid (levothyroxine) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/021402s038lbl.pdf"),
    _s("LBL_DOXYCYCLINE", "Doxycycline prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2025/050795s037lbl.pdf"),
    _s("LBL_CIPROFLOXACIN", "Cipro (ciprofloxacin) prescribing information", "DailyMed (NLM)",
       "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=888dc7f9-ad9c-4c00-8d50-8ddfd9bd27c0"),
    _s("LBL_TEGRETOL", "Tegretol (carbamazepine) prescribing information", "Novartis",
       "https://www.novartis.com/us-en/sites/novartis_us/files/tegretol.pdf"),
    _s("LBL_DEPAKOTE", "Depakote (divalproex) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2026/018723s073lbl.pdf"),
    _s("LBL_AZATHIOPRINE", "Imuran (azathioprine) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/016324s040lbl.pdf"),
    _s("LBL_ENALAPRIL", "Enalapril maleate prescribing information", "DailyMed (NLM)",
       "https://dailymed.nlm.nih.gov/dailymed/fda/fdaDrugXsl.cfm?setid=964d561a-2e04-4ad9-9762-932419ee19ae&type=display"),
    _s("LBL_VERAPAMIL", "Calan SR (verapamil) prescribing information", "Pfizer",
       "https://labeling.pfizer.com/showlabeling.aspx?id=534"),
    _s("LBL_PIOGLITAZONE", "Actos (pioglitazone) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2017/021073s049lbl.pdf"),
    _s("LBL_MISOPROSTOL", "Cytotec (misoprostol) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2018/019268s051lbl.pdf"),
    _s("LBL_ISOTRETINOIN", "Isotretinoin prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2023/021951s024%2C211913s011lbl.pdf"),
    _s("LBL_LEFLUNOMIDE", "Arava (leflunomide) prescribing information", "US FDA",
       "https://www.accessdata.fda.gov/drugsatfda_docs/label/2024/020905s033lbl.pdf"),
    _s("FDA_OPIOID_BENZO", "FDA requires strong warnings for opioids and benzodiazepines used together (2016, archived)", "US FDA",
       "https://web.archive.org/web/20190914132703/https:/www.fda.gov/news-events/press-announcements/fda-requires-strong-warnings-opioid-analgesics-prescription-opioid-cough-products-and-benzodiazepine"),
    _s("FDA_GABAPENTINOID", "Gabapentin and pregabalin: serious breathing problems (Drug Safety Communication, 2019)", "US FDA",
       "https://www.fda.gov/safety/medical-product-safety-information/neurontin-gralise-horizant-gabapentin-and-lyrica-lyrica-cr-pregabalin-drug-safety-communication"),
    _s("FDA_STATIN_PREGNANCY", "FDA requests removal of strongest warning against statins during pregnancy (2021)", "US FDA",
       "https://www.fda.gov/drugs/drug-safety-and-availability/fda-requests-removal-strongest-warning-against-using-cholesterol-lowering-statins-during-pregnancy"),
    _s("FDA_NSAID_PREGNANCY", "NSAIDs: avoid use in pregnancy at 20 weeks or later (Drug Safety Communication)", "US FDA",
       "https://www.fda.gov/drugs/drug-safety-and-availability/fda-recommends-avoiding-use-nsaids-pregnancy-20-weeks-or-later-because-they-can-result-low-amniotic"),
    _s("FDA_NSAID_CV", "FDA strengthens warning of heart attack and stroke risk for non-aspirin NSAIDs (2015, archived)", "US FDA",
       "https://web.archive.org/web/20150711004922/http:/www.fda.gov/ForConsumers/ConsumerUpdates/ucm453610.htm"),
    _s("PMC_SSRI_TRIPTAN", "The FDA alert on serotonin syndrome with combined use of SSRIs or SNRIs and triptans: an analysis of the 29 case reports", "Medscape General Medicine (PMC)",
       "https://pmc.ncbi.nlm.nih.gov/articles/PMC2100123/"),
    _s("CDC_MEC", "US Medical Eligibility Criteria for Contraceptive Use: combined hormonal contraceptives", "US CDC",
       "https://www.cdc.gov/contraception/hcp/usmec/combined-hormonal-contraceptives.html"),
    _s("CPIC_G6PD", "CPIC guideline for medication use in G6PD deficiency", "CPIC",
       "https://files.cpicpgx.org/data/guideline/publication/G6PD/2022/36049896.pdf"),
    _s("JACI_DRUG_ALLERGY_2022", "Drug allergy: a 2022 practice parameter update", "J Allergy Clin Immunol",
       "https://www.jacionline.org/article/S0091-6749(22)01186-1/fulltext"),
    _s("DAILYMED", "DailyMed: current US prescribing information (search by drug)", "NLM",
       "https://dailymed.nlm.nih.gov/dailymed/"),
])


# Sources whose text was fetched on 2026-11-27 and searched for the interacting drug
# names the rules rely on. Every other source was located but its claim text has not been
# machine-checked yet; the pharmacist review covers those first.
TEXT_CHECKED_SOURCE_IDS: frozenset[str] = frozenset({
    "ISMP_TALLMAN", "LBL_TIZANIDINE", "LBL_CIPROFLOXACIN", "LBL_SIMVASTATIN", "LBL_COLCHICINE",
    "LBL_WARFARIN", "LBL_LEVOTHYROXINE", "LBL_DOXYCYCLINE", "LBL_ATORVASTATIN",
})


# ---------------------------------------------------------------------------
# Ingredient groups (canonical, lower-case names as produced by split_ingredients)
# ---------------------------------------------------------------------------
_ASPIRIN = frozenset({"aspirin"})

NSAIDS_NON_ASPIRIN = frozenset({
    "ibuprofen", "diclofenac", "ketoprofen", "naproxen", "meloxicam", "celecoxib",
    "indomethacin", "piroxicam", "etoricoxib", "ketorolac", "mefenamic acid",
    "flurbiprofen", "aceclofenac", "lornoxicam", "nimesulide", "dexketoprofen",
    "dexibuprofen", "tenoxicam", "nabumetone", "sulindac", "oxaprozin",
})
NSAIDS = NSAIDS_NON_ASPIRIN | _ASPIRIN

ACE_INHIBITORS = frozenset({
    "captopril", "enalapril", "lisinopril", "ramipril", "perindopril", "fosinopril",
    "benazepril", "quinapril", "imidapril", "cilazapril",
})
ARBS = frozenset({
    "losartan", "valsartan", "candesartan", "irbesartan", "telmisartan", "olmesartan",
    "azilsartan", "eprosartan",
})
ACE_ARBS = ACE_INHIBITORS | ARBS

FLUOROQUINOLONES = frozenset({"ciprofloxacin", "levofloxacin", "moxifloxacin", "ofloxacin", "norfloxacin"})
MACROLIDES = frozenset({"clarithromycin", "erythromycin", "azithromycin"})
SSRIS = frozenset({"fluoxetine", "sertraline", "escitalopram", "paroxetine", "citalopram", "fluvoxamine"})
SNRIS = frozenset({"venlafaxine", "desvenlafaxine", "duloxetine"})
TCAS = frozenset({"amitriptyline", "nortriptyline", "imipramine", "clomipramine"})
MAOIS = frozenset({"phenelzine", "tranylcypromine", "isocarboxazid", "moclobemide", "selegiline", "rasagiline", "linezolid"})
TRIPTANS = frozenset({"sumatriptan", "rizatriptan", "zolmitriptan", "eletriptan", "naratriptan"})
SYSTEMIC_STEROIDS = frozenset({
    "prednisone", "prednisolone", "dexamethasone", "methylprednisolone", "hydrocortisone", "betamethasone",
})
STATINS_NON_SIMVA = frozenset({"atorvastatin", "rosuvastatin", "pravastatin", "fluvastatin", "pitavastatin"})
STATINS = STATINS_NON_SIMVA | frozenset({"simvastatin", "lovastatin"})
AZOLE_ANTIFUNGALS = frozenset({"fluconazole", "miconazole", "ketoconazole", "itraconazole", "voriconazole", "posaconazole"})
STRONG_3A4_AZOLES = frozenset({"ketoconazole", "itraconazole", "voriconazole", "posaconazole"})
OPIOIDS = frozenset({"tramadol", "codeine", "morphine", "oxycodone", "hydrocodone", "fentanyl", "methadone", "pethidine", "buprenorphine", "tapentadol"})
BENZODIAZEPINES = frozenset({"alprazolam", "diazepam", "clonazepam", "lorazepam", "bromazepam", "midazolam", "clobazam", "oxazepam"})
SEDATIVE_HYPNOTICS = frozenset({"zolpidem", "zopiclone", "phenobarbital"})
GABAPENTINOIDS = frozenset({"gabapentin", "pregabalin"})
DOACS_LMWH = frozenset({"rivaroxaban", "apixaban", "dabigatran", "edoxaban", "enoxaparin"})
ANTICOAGULANTS = DOACS_LMWH | frozenset({"warfarin"})
BETA_BLOCKERS = frozenset({
    "propranolol", "atenolol", "metoprolol", "bisoprolol", "carvedilol", "nebivolol", "nadolol", "timolol", "sotalol", "labetalol",
})
NON_DHP_CCBS = frozenset({"verapamil", "diltiazem"})
THIAZIDES = frozenset({"hydrochlorothiazide", "indapamide", "chlorthalidone"})
LOOP_DIURETICS = frozenset({"furosemide", "torasemide", "bumetanide"})
POTASSIUM_RAISING = frozenset({
    "spironolactone", "eplerenone", "amiloride", "triamterene", "trimethoprim",
    "potassium",
})
SULFONYLUREAS = frozenset({"glibenclamide", "glimepiride", "gliclazide", "glipizide", "tolbutamide"})
CATIONS = frozenset({"iron", "calcium", "magnesium", "aluminum", "aluminium", "zinc", "antacid", "sucralfate"})
ENZYME_INDUCERS = frozenset({"rifampicin", "rifabutin", "carbamazepine", "phenytoin", "phenobarbital", "primidone", "oxcarbazepine"})
HORMONAL_CONTRACEPTIVES = frozenset({
    "ethinylestradiol", "levonorgestrel", "norethisterone", "drospirenone", "desogestrel", "gestodene", "dienogest",
    "norgestimate", "etonogestrel", "cyproterone",
})
QT_KNOWN_RISK = frozenset({
    "amiodarone", "azithromycin", "chlorpromazine", "ciprofloxacin", "citalopram", "clarithromycin", "domperidone",
    "erythromycin", "escitalopram", "fluconazole", "haloperidol", "hydroxychloroquine", "levofloxacin", "methadone",
    "moxifloxacin", "ofloxacin", "ondansetron", "sotalol", "sulpiride", "thioridazine",
})
NITRATES = frozenset({"nitroglycerin", "isosorbide", "isosorbide mononitrate", "isosorbide dinitrate"})
PDE5_INHIBITORS = frozenset({"sildenafil", "tadalafil", "vardenafil", "avanafil"})
CARBAPENEMS = frozenset({"meropenem", "imipenem", "ertapenem"})


@dataclass(frozen=True)
class DdiRule:
    rule_id: str
    level: str
    group_a: frozenset[str]
    group_b: frozenset[str]
    title_en: str
    title_ar: str
    detail_en: str
    detail_ar: str
    source_ids: tuple[str, ...]
    # A rule where both groups are the same set only fires for two DIFFERENT ingredients.


def _r(rule_id, level, a, b, title_en, title_ar, detail_en, detail_ar, *source_ids) -> DdiRule:
    return DdiRule(rule_id, level, frozenset(a), frozenset(b), title_en, title_ar, detail_en, detail_ar, tuple(source_ids))


DDI_RULES: tuple[DdiRule, ...] = (
    # --- Anticoagulants and antiplatelets -------------------------------------------------
    _r("warfarin_bleeding", "major", {"warfarin"}, NSAIDS | {"metronidazole"},
       "Major Interaction: Warfarin + NSAID / Metronidazole",
       "تداخل خطير: وارفارين مع مسكن مضاد للالتهاب أو ميترونيدازول",
       "High risk of severe bleeding and elevated INR. Avoid the combination or contact the prescriber.",
       "خطر مرتفع لحدوث نزيف حاد وارتفاع سيولة الدم (INR). يُمنع الجمع إلا بمراجعة الطبيب المعالج فوراً.",
       "LBL_WARFARIN"),
    _r("warfarin_azole_antifungal", "major", {"warfarin"}, AZOLE_ANTIFUNGALS,
       "Major Interaction: Warfarin + Azole Antifungal",
       "تداخل خطير: وارفارين مع مضاد فطريات (أزول)",
       "CYP2C9/CYP3A4 inhibition raises warfarin levels and INR with a bleeding risk. Contact the prescriber for INR monitoring.",
       "تثبيط إنزيمات الكبد يرفع مستوى الوارفارين وسيولة الدم ويزيد خطر النزيف. يلزم الرجوع للطبيب لمتابعة INR.",
       "LBL_WARFARIN", "FDA_CYP_TABLE"),
    _r("warfarin_amiodarone", "major", {"warfarin"}, {"amiodarone"},
       "Major Interaction: Warfarin + Amiodarone",
       "تداخل خطير: وارفارين مع أميودارون",
       "Amiodarone raises INR substantially and for weeks after stopping. The warfarin dose usually needs reduction under INR monitoring.",
       "الأميودارون يرفع INR بشكل كبير ولأسابيع بعد إيقافه. غالباً يلزم تقليل جرعة الوارفارين مع متابعة INR.",
       "LBL_WARFARIN"),
    _r("warfarin_cotrimoxazole", "major", {"warfarin"}, {"trimethoprim", "sulfamethoxazole"},
       "Major Interaction: Warfarin + Co-trimoxazole",
       "تداخل خطير: وارفارين مع كوتريموكسازول",
       "Co-trimoxazole markedly increases the anticoagulant effect and bleeding risk. Avoid or monitor INR closely.",
       "الكوتريموكسازول يزيد تأثير الوارفارين وخطر النزيف بشكل واضح. يُفضل تجنب الجمع أو متابعة INR عن قرب.",
       "LBL_WARFARIN"),
    _r("warfarin_antibiotic_inr", "moderate", {"warfarin"}, FLUOROQUINOLONES | {"clarithromycin", "erythromycin"},
       "INR Rise Risk: Warfarin + Fluoroquinolone / Macrolide",
       "تحذير: ارتفاع INR (وارفارين مع كينولون أو ماكروليد)",
       "These antibiotics can raise INR. Check INR a few days after starting or stopping the antibiotic.",
       "هذه المضادات الحيوية قد ترفع INR. يُنصح بقياس INR بعد أيام من بدء أو إيقاف المضاد.",
       "LBL_WARFARIN"),
    _r("warfarin_rifampicin", "major", {"warfarin"}, {"rifampicin"},
       "Major Interaction: Warfarin + Rifampicin",
       "تداخل خطير: وارفارين مع ريفامبيسين",
       "Rifampicin induces warfarin metabolism and can make it ineffective (clot risk). The warfarin dose usually needs to rise under INR monitoring.",
       "الريفامبيسين يسرّع تكسير الوارفارين وقد يُفقده تأثيره (خطر جلطات). غالباً تلزم زيادة الجرعة مع متابعة INR.",
       "LBL_WARFARIN", "FDA_CYP_TABLE"),
    _r("doac_lmwh_nsaid_bleeding", "major", DOACS_LMWH, NSAIDS,
       "Major Interaction: Anticoagulant + NSAID",
       "تداخل خطير: مضاد تجلط مع مسكن مضاد للالتهاب",
       "NSAIDs and aspirin increase the bleeding risk with rivaroxaban, apixaban, dabigatran, edoxaban and enoxaparin. Avoid unless the prescriber advises.",
       "المسكنات والأسبرين تزيد خطر النزيف مع مضادات التجلط الحديثة والإينوكسابارين. يُفضل تجنبها إلا بأمر الطبيب.",
       "DAILYMED", "FDA_NSAID_CV"),
    _r("antithrombotic_stacking", "major", ANTICOAGULANTS, {"clopidogrel"},
       "Major Interaction: Anticoagulant + Clopidogrel",
       "تداخل خطير: مضاد تجلط مع كلوبيدوجريل",
       "Combining an anticoagulant with an antiplatelet raises bleeding risk. Confirm the prescriber intends this combination.",
       "الجمع بين مضاد التجلط ومضاد الصفائح يزيد خطر النزيف. تأكد أن الطبيب قصد هذا الجمع.",
       "LBL_CLOPIDOGREL", "LBL_WARFARIN"),
    _r("clopidogrel_nsaid_gi_bleeding", "moderate", {"clopidogrel"}, NSAIDS,
       "GI Bleeding Risk: Clopidogrel + NSAID",
       "تحذير: خطر نزيف الجهاز الهضمي (كلوبيدوجريل مع مسكن)",
       "NSAIDs add to the gastrointestinal bleeding risk of clopidogrel. Prefer paracetamol for pain if possible.",
       "المسكنات المضادة للالتهاب تزيد خطر نزيف المعدة مع الكلوبيدوجريل. يُفضل الباراسيتامول للألم إن أمكن.",
       "LBL_CLOPIDOGREL"),
    _r("clopidogrel_ppi", "moderate", {"clopidogrel"}, {"omeprazole", "esomeprazole"},
       "Reduced Efficacy: Clopidogrel + Omeprazole/Esomeprazole",
       "نقص فاعلية: كلوبيدوجريل مع أوميبرازول/إيزوميبرازول",
       "CYP2C19 inhibition reduces clopidogrel activation. FDA advises avoiding the combination; pantoprazole is a common alternative.",
       "يقلل تنشيط الكلوبيدوجريل المضاد للتجلط. توصي FDA بتجنب الجمع؛ بانتوبرازول بديل شائع.",
       "FDA_CLOPIDOGREL_PPI", "LBL_CLOPIDOGREL"),
    # --- Cardiovascular ------------------------------------------------------------------
    _r("pde5_nitrates", "contraindicated", PDE5_INHIBITORS, NITRATES,
       "Contraindicated: PDE5 Inhibitor + Nitrate",
       "تداخل ممنوع: منشط جنسي (PDE5) مع موسع شرايين (نترات)",
       "Risk of life-threatening hypotension. Do not dispense together.",
       "يسبب هبوطاً حاداً ومهدداً للحياة في ضغط الدم. لا يُصرفان معاً.",
       "LBL_SILDENAFIL"),
    _r("pde5_cyp3a4_inhibitors", "moderate", PDE5_INHIBITORS, {"clarithromycin", "erythromycin", "ketoconazole", "itraconazole"},
       "Higher PDE5 Levels: PDE5 Inhibitor + Strong CYP3A4 Inhibitor",
       "تحذير: ارتفاع مستوى منشط PDE5 مع مثبط قوي لإنزيمات الكبد",
       "These drugs raise sildenafil/tadalafil exposure. A lower starting dose is advised; ask the prescriber.",
       "هذه الأدوية ترفع تركيز الدواء في الدم. يُنصح ببدء جرعة أقل بعد مراجعة الطبيب.",
       "LBL_SILDENAFIL", "FDA_CYP_TABLE"),
    _r("raas_hyperkalemia", "moderate", ACE_ARBS, POTASSIUM_RAISING,
       "Hyperkalemia Risk: ACEi/ARB + Potassium-Raising Drug",
       "تحذير: ارتفاع البوتاسيوم (دواء ضغط مع دواء يرفع البوتاسيوم)",
       "Concurrent use may cause dangerous hyperkalemia; monitor serum potassium and renal function.",
       "الجمع بينهما قد يرفع نسبة البوتاسيوم بالدم؛ يُنصح بمتابعة البوتاسيوم ووظائف الكلى.",
       "LBL_ENALAPRIL"),
    _r("ace_arb_dual_blockade", "moderate", ACE_INHIBITORS, ARBS,
       "Dual RAAS Blockade: ACE Inhibitor + ARB",
       "تحذير: حصار مزدوج لنظام الرينين (مثبط ACE مع ARB)",
       "Dual blockade raises the risk of hypotension, hyperkalemia and renal impairment. Confirm the prescriber intends it.",
       "الجمع يزيد خطر هبوط الضغط وارتفاع البوتاسيوم وقصور الكلى. تأكد أن الطبيب قصد هذا الجمع.",
       "LBL_ENALAPRIL"),
    _r("ace_arb_nsaid_renal", "moderate", ACE_ARBS, NSAIDS_NON_ASPIRIN,
       "Renal Risk: ACEi/ARB + NSAID",
       "تحذير: خطر على الكلى (دواء ضغط مع مسكن مضاد للالتهاب)",
       "NSAIDs can worsen kidney function and blunt the blood-pressure effect, especially with a diuretic or in the elderly.",
       "المسكنات قد تضعف وظائف الكلى وتقلل تأثير دواء الضغط، خاصة مع مدر للبول أو كبار السن.",
       "LBL_ENALAPRIL"),
    _r("beta_blocker_non_dhp_ccb", "major", BETA_BLOCKERS, NON_DHP_CCBS,
       "Major Interaction: Beta-Blocker + Verapamil/Diltiazem",
       "تداخل خطير: حاصر بيتا مع فيراباميل أو ديلتيازيم",
       "Risk of severe bradycardia, AV block and heart failure. Needs prescriber supervision.",
       "خطر بطء شديد في القلب وحصار الأذين البطيني وفشل القلب. يلزم إشراف الطبيب.",
       "LBL_VERAPAMIL"),
    _r("digoxin_arrhythmia", "major", {"digoxin"}, {"amiodarone", "verapamil", "diltiazem", "clarithromycin", "erythromycin"},
       "Major Interaction: Digoxin + Amiodarone / Verapamil / Macrolide",
       "تداخل خطير: ديجوكسين مع أميودارون أو فيراباميل أو ماكروليد",
       "Raises digoxin levels (toxicity, bradycardia, arrhythmia). Digoxin dose and level usually need review.",
       "يرفع مستوى الديجوكسين في الدم مما قد يسبب تسمماً واضطراباً في نبضات القلب. غالباً تلزم مراجعة الجرعة.",
       "FDA_CYP_TABLE", "DAILYMED"),
    _r("digoxin_diuretic_hypokalemia", "moderate", {"digoxin"}, LOOP_DIURETICS | THIAZIDES,
       "Hypokalemia Risk: Digoxin + Diuretic",
       "تحذير: نقص البوتاسيوم (ديجوكسين مع مدر للبول)",
       "Low potassium or magnesium increases digoxin toxicity. Monitor electrolytes.",
       "نقص البوتاسيوم أو المغنيسيوم يزيد سمية الديجوكسين. يُنصح بمتابعة الأملاح.",
       "DAILYMED"),
    _r("qt_prolongation_pair", "moderate", QT_KNOWN_RISK, QT_KNOWN_RISK,
       "QT Prolongation Risk: Two QT-Prolonging Drugs",
       "تحذير: خطر إطالة QT (دوائان يطيلان QT)",
       "Both drugs are on the CredibleMeds 'known risk of torsades de pointes' list. Combined use raises the risk of a dangerous arrhythmia. Ask the prescriber about an ECG and potassium/magnesium.",
       "كلا الدوائين ضمن قائمة CredibleMeds (خطر معروف لاضطراب نظم خطير). الجمع يزيد الخطر. اسأل الطبيب عن رسم القلب والبوتاسيوم والمغنيسيوم.",
       "CREDIBLEMEDS"),
    # --- Statins -------------------------------------------------------------------------
    _r("simvastatin_lovastatin_strong_inhibitors", "contraindicated", {"simvastatin", "lovastatin"},
       {"clarithromycin", "erythromycin", "gemfibrozil", "cyclosporine"} | STRONG_3A4_AZOLES,
       "Contraindicated: Simvastatin/Lovastatin + Strong CYP3A4 Inhibitor or Gemfibrozil",
       "تداخل ممنوع: سيمفاستاتين/لوفاستاتين مع مثبط قوي أو جمفيبروزيل",
       "Greatly increases statin levels and the risk of myopathy and rhabdomyolysis. The label contraindicates the combination.",
       "يرفع مستوى الستاتين بشكل كبير ويزيد خطر تحلل العضلات. النشرة الرسمية تمنع الجمع.",
       "LBL_SIMVASTATIN", "FDA_CYP_TABLE"),
    _r("statin_macrolide_dose_limit", "moderate", {"clarithromycin", "erythromycin"}, {"atorvastatin"},
       "Myopathy Risk: Macrolide + Atorvastatin",
       "تحذير: آلام عضلات (ماكروليد مع أتورفاستاتين)",
       "CYP3A4 inhibition raises atorvastatin levels. The label caps the atorvastatin dose with clarithromycin; consider pausing the statin.",
       "يرفع تركيز الأتورفاستاتين. النشرة تحدد سقفاً للجرعة مع كلاريثروميسين؛ يمكن إيقاف الستاتين مؤقتاً.",
       "LBL_ATORVASTATIN"),
    _r("statin_gemfibrozil", "major", STATINS_NON_SIMVA, {"gemfibrozil"},
       "Major Interaction: Statin + Gemfibrozil",
       "تداخل خطير: ستاتين مع جمفيبروزيل",
       "Raises the risk of myopathy and rhabdomyolysis. Avoid the combination.",
       "يزيد خطر تحلل العضلات. يُنصح بتجنب الجمع.",
       "LBL_ATORVASTATIN", "LBL_SIMVASTATIN"),
    _r("simvastatin_dose_cap", "moderate", {"simvastatin"}, {"amlodipine", "amiodarone", "diltiazem", "verapamil"},
       "Dose Limit: Simvastatin + Amlodipine/Amiodarone/Verapamil/Diltiazem",
       "تحذير: حد أقصى لجرعة سيمفاستاتين مع هذه الأدوية",
       "The label caps the simvastatin dose with these drugs because of myopathy risk. Check the dose.",
       "النشرة تحدد حداً أقصى لجرعة السيمفاستاتين مع هذه الأدوية بسبب خطر آلام العضلات. راجع الجرعة.",
       "LBL_SIMVASTATIN"),
    # --- Anti-infectives -----------------------------------------------------------------
    _r("quinolone_cations", "moderate", FLUOROQUINOLONES, CATIONS,
       "Absorption Chelation: Fluoroquinolone + Multivalent Cations",
       "تداخل امتصاص: مضاد حيوي كينولون مع حديد/كالسيوم/مضاد حموضة",
       "Iron, calcium, magnesium, zinc, aluminium or antacids markedly reduce antibiotic absorption. Separate doses by at least 2 hours before or 6 hours after, as the product label states.",
       "المعادن ومضادات الحموضة تقلل امتصاص المضاد الحيوي بشكل كبير. يجب الفصل بين الجرعتين حسب نشرة المنتج.",
       "LBL_CIPROFLOXACIN"),
    _r("tetracycline_cations", "moderate", {"doxycycline", "tetracycline", "minocycline"}, CATIONS | {"bismuth"},
       "Absorption Chelation: Tetracycline + Multivalent Cations",
       "تداخل امتصاص: تتراسيكلين مع حديد/كالسيوم/مضاد حموضة",
       "Iron, calcium, magnesium, aluminium and antacids reduce tetracycline absorption. Separate the doses by several hours.",
       "الحديد والكالسيوم والمغنيسيوم ومضادات الحموضة تقلل امتصاص التتراسيكلين. افصل بين الجرعتين بعدة ساعات.",
       "LBL_DOXYCYCLINE"),
    _r("fluoroquinolone_corticosteroid_tendon", "major", FLUOROQUINOLONES, SYSTEMIC_STEROIDS,
       "Tendon Rupture Risk: Fluoroquinolone + Corticosteroid",
       "تحذير: خطر تمزق الأوتار (كينولون مع كورتيزون)",
       "The fluoroquinolone boxed warning names concurrent corticosteroids as a risk factor for tendinitis and tendon rupture, especially over age 60.",
       "التحذير المشدد على الكينولونات يذكر الكورتيزون كعامل خطر لالتهاب وتمزق الأوتار، خاصة فوق 60 سنة.",
       "LBL_CIPROFLOXACIN"),
    _r("fluoroquinolone_dysglycemia", "moderate", FLUOROQUINOLONES, SULFONYLUREAS | {"insulin"},
       "Blood Sugar Risk: Fluoroquinolone + Antidiabetic",
       "تحذير: اضطراب سكر الدم (كينولون مع دواء سكر)",
       "Fluoroquinolones can cause severe low or high blood sugar, mostly in diabetics on sulfonylureas or insulin. Advise glucose monitoring.",
       "الكينولونات قد تسبب هبوطاً أو ارتفاعاً شديداً في السكر، خاصة لمرضى السكر على سلفونيل يوريا أو إنسولين. انصح بقياس السكر.",
       "LBL_CIPROFLOXACIN"),
    _r("theophylline_inhibitors", "major", {"theophylline"}, {"ciprofloxacin", "clarithromycin", "erythromycin", "fluvoxamine"},
       "Major Interaction: Theophylline + Ciprofloxacin / Macrolide / Fluvoxamine",
       "تداخل خطير: ثيوفيلين مع سيبروفلوكساسين أو ماكروليد أو فلوفوكسامين",
       "Raises theophylline levels; toxicity can cause seizures and arrhythmia. Dose reduction and level monitoring are usually needed.",
       "يرفع مستوى الثيوفيلين وقد يسبب تشنجات واضطراب نبض. غالباً تلزم تقليل الجرعة ومتابعة مستواه.",
       "LBL_CIPROFLOXACIN", "FDA_CYP_TABLE"),
    _r("tizanidine_cyp1a2_inhibitors", "contraindicated", {"tizanidine"}, {"ciprofloxacin", "fluvoxamine"},
       "Contraindicated: Tizanidine + Ciprofloxacin / Fluvoxamine",
       "تداخل ممنوع: تيزانيدين مع سيبروفلوكساسين أو فلوفوكسامين",
       "Strong CYP1A2 inhibition multiplies tizanidine levels: severe hypotension and sedation. The label contraindicates it.",
       "تثبيط إنزيم CYP1A2 يضاعف مستوى التيزانيدين: هبوط حاد في الضغط ونعاس شديد. النشرة تمنع الجمع.",
       "LBL_TIZANIDINE"),
    _r("macrolide_colchicine", "major", {"clarithromycin", "erythromycin"}, {"colchicine"},
       "Major Interaction: Macrolide + Colchicine",
       "تداخل خطير: ماكروليد مع كولشيسين",
       "Raises colchicine levels; fatal toxicity has been reported, especially with kidney or liver disease. Dose reduction or an alternative antibiotic is needed.",
       "يرفع مستوى الكولشيسين وسُجلت حالات تسمم قاتلة، خاصة مع أمراض الكلى أو الكبد. يلزم تقليل الجرعة أو بديل للمضاد.",
       "LBL_COLCHICINE"),
    _r("methotrexate_toxicity", "major", {"methotrexate"}, NSAIDS | {"trimethoprim", "sulfamethoxazole"},
       "Major Toxicity: Methotrexate + NSAID / Co-trimoxazole",
       "تداخل خطير: ميثوتريكسات مع مسكن NSAID أو سلفا/ترايميثوبريم",
       "Reduced renal clearance or added antifolate effect can cause severe bone marrow suppression. Avoid, or monitor closely.",
       "يقلل الطرح أو يزيد التأثير المضاد للفولات وقد يسبب هبوطاً حاداً في خلايا الدم. يُنصح بالتجنب أو المتابعة الدقيقة.",
       "DAILYMED"),
    _r("methotrexate_penicillins", "moderate", {"methotrexate"}, {"amoxicillin", "ampicillin", "penicillin", "piperacillin"},
       "Methotrexate Levels: Methotrexate + Penicillin",
       "تحذير: مستوى الميثوتريكسات (مع بنسلين)",
       "Penicillins can reduce renal clearance of methotrexate. Monitor for toxicity.",
       "البنسلينات قد تقلل طرح الميثوتريكسات بالكلى. تُراقب علامات السمية.",
       "DAILYMED"),
    # --- CNS -----------------------------------------------------------------------------
    _r("opioid_benzodiazepine", "major", OPIOIDS, BENZODIAZEPINES | SEDATIVE_HYPNOTICS,
       "Major Interaction: Opioid + Benzodiazepine / Sedative",
       "تداخل خطير: أفيوني مع بنزوديازيبين أو منوم",
       "Boxed warning: profound sedation, respiratory depression, coma and death. Reserve for patients with no alternative, at the lowest doses.",
       "تحذير مشدد: نعاس شديد وهبوط في التنفس وغيبوبة ووفاة. لا يُستخدم إلا عند عدم وجود بديل وبأقل جرعة.",
       "FDA_OPIOID_BENZO"),
    _r("opioid_gabapentinoid", "moderate", OPIOIDS, GABAPENTINOIDS,
       "Breathing Risk: Opioid + Gabapentin/Pregabalin",
       "تحذير: خطر التنفس (أفيوني مع جابابنتين/بريجابالين)",
       "FDA warns of serious respiratory depression when gabapentinoids are combined with opioids or other CNS depressants, especially in the elderly or with lung disease.",
       "تحذر FDA من هبوط التنفس عند الجمع مع الأفيونات أو مثبطات الجهاز العصبي، خاصة لكبار السن أو مرضى الصدر.",
       "FDA_GABAPENTINOID"),
    _r("ssri_maoi", "contraindicated", SSRIS | SNRIS | TCAS | {"tramadol"}, MAOIS,
       "Contraindicated: Antidepressant/Tramadol + MAO Inhibitor (incl. Linezolid)",
       "تداخل ممنوع: مضاد اكتئاب أو ترامادول مع مثبط MAO (ومنه لينزوليد)",
       "Risk of serotonin syndrome and hypertensive crisis. Labels contraindicate the combination.",
       "خطر متلازمة السيروتونين وأزمة ارتفاع الضغط. النشرات تمنع الجمع.",
       "DAILYMED", "FDA_CYP_TABLE"),
    _r("ssri_tramadol", "major", SSRIS | SNRIS | TCAS | {"trazodone"}, {"tramadol"},
       "Major Interaction: Antidepressant + Tramadol",
       "تداخل خطير: مضاد اكتئاب مع ترامادول",
       "High risk of serotonin syndrome and lowered seizure threshold. Fluoxetine and paroxetine also reduce tramadol activation. Avoid co-administration.",
       "خطر مرتفع لمتلازمة السيروتونين والتشنجات. الفلوكسيتين والباروكسيتين يقللان أيضاً تنشيط الترامادول. يُنصح بتجنب الجمع.",
       "DAILYMED", "FDA_CYP_TABLE"),
    _r("ssri_triptan", "moderate", SSRIS | SNRIS, TRIPTANS,
       "Serotonin Syndrome Risk: SSRI/SNRI + Triptan",
       "تحذير: متلازمة السيروتونين (مضاد اكتئاب مع تريبتان)",
       "Rare but serious. Advise the patient to report agitation, fever, tremor or fast heartbeat at once.",
       "نادر لكنه خطير. انصح المريض بالإبلاغ فوراً عن التهيج أو الحمى أو الرعشة أو سرعة النبض.",
       "PMC_SSRI_TRIPTAN"),
    _r("lithium_toxicity", "major", {"lithium"}, NSAIDS_NON_ASPIRIN | ACE_ARBS | THIAZIDES,
       "Major Interaction: Lithium + NSAID / ACEi / ARB / Thiazide",
       "تداخل خطير: ليثيوم مع مسكن أو دواء ضغط أو مدر ثيازيدي",
       "These drugs reduce lithium clearance and can cause lithium toxicity. Lithium levels must be monitored.",
       "هذه الأدوية تقلل طرح الليثيوم وقد تسبب تسمماً. يجب متابعة مستوى الليثيوم.",
       "LBL_LITHIUM"),
    _r("carbamazepine_macrolide", "major", {"carbamazepine"}, {"clarithromycin", "erythromycin"},
       "Major Interaction: Carbamazepine + Macrolide",
       "تداخل خطير: كاربامازيبين مع ماكروليد",
       "CYP3A4 inhibition raises carbamazepine to toxic levels (dizziness, ataxia, arrhythmia). Avoid or monitor levels.",
       "يرفع الكاربامازيبين لمستويات سامة (دوخة واضطراب اتزان ونبض). يُنصح بالتجنب أو متابعة المستوى.",
       "LBL_TEGRETOL", "FDA_CYP_TABLE"),
    _r("phenytoin_inhibitors", "moderate", {"phenytoin"}, {"fluconazole", "miconazole", "isoniazid"},
       "Phenytoin Levels: Phenytoin + Fluconazole/Miconazole/Isoniazid",
       "تحذير: مستوى الفينيتوين (مع فلوكونازول أو ميكونازول أو أيزونيازيد)",
       "These drugs can raise phenytoin to toxic levels. Monitor levels and signs of toxicity.",
       "قد ترفع هذه الأدوية الفينيتوين لمستويات سامة. تُتابع المستويات وعلامات السمية.",
       "FDA_CYP_TABLE", "FLOCKHART"),
    _r("valproate_carbapenem", "major", {"valproic acid"}, CARBAPENEMS,
       "Major Interaction: Valproate + Carbapenem",
       "تداخل خطير: فالبروات مع كاربابينيم",
       "Carbapenems sharply lower valproate levels and can trigger seizures. The label advises against the combination.",
       "الكاربابينيم يخفض مستوى الفالبروات بشدة وقد يسبب تشنجات. النشرة تنصح بتجنب الجمع.",
       "LBL_DEPAKOTE"),
    # --- Endocrine and other ---------------------------------------------------------------
    _r("metformin_glycemic_dehydration", "minor", {"metformin"}, SYSTEMIC_STEROIDS | LOOP_DIURETICS | {"iohexol", "iopamidol", "iodixanol"},
       "Clinical Advisory: Metformin Monitoring Required",
       "تنبيه إكلينيكي: متابعة السكر / الكلى مع ميتفورمين",
       "Systemic steroids may raise blood glucose; loop diuretics or iodinated contrast increase dehydration and lactic acidosis risk.",
       "الكورتيزون قد يرفع سكر الدم، ومدرات البول أو الصبغات تستدعي الحذر من الجفاف ووظائف الكلى مع الميتفورمين.",
       "DAILYMED"),
    _r("sulfonylurea_azole_hypoglycemia", "moderate", SULFONYLUREAS, {"fluconazole", "miconazole", "trimethoprim", "sulfamethoxazole"},
       "Hypoglycemia Risk: Sulfonylurea + Azole / Co-trimoxazole",
       "تحذير: هبوط السكر (سلفونيل يوريا مع مضاد فطريات أو كوتريموكسازول)",
       "These drugs can raise sulfonylurea levels and cause severe hypoglycemia. Advise glucose monitoring.",
       "هذه الأدوية قد ترفع مستوى السلفونيل يوريا وتسبب هبوطاً شديداً في السكر. انصح بقياس السكر.",
       "FDA_CYP_TABLE", "FLOCKHART"),
    _r("levothyroxine_absorption", "moderate", {"levothyroxine"}, CATIONS | {"cholestyramine", "omeprazole", "esomeprazole", "pantoprazole"},
       "Absorption Reduced: Levothyroxine + Calcium/Iron/Antacid/PPI",
       "تحذير: نقص امتصاص الليفوثيروكسين (مع كالسيوم أو حديد أو مضاد حموضة)",
       "These products reduce levothyroxine absorption. Take levothyroxine on an empty stomach and separate by about 4 hours; recheck TSH if started or stopped.",
       "هذه المنتجات تقلل امتصاص الليفوثيروكسين. يؤخذ على معدة فارغة مع فاصل نحو 4 ساعات، وتُراجع TSH عند البدء أو الإيقاف.",
       "LBL_LEVOTHYROXINE"),
    _r("allopurinol_azathioprine", "major", {"allopurinol"}, {"azathioprine", "mercaptopurine"},
       "Major Interaction: Allopurinol + Azathioprine/Mercaptopurine",
       "تداخل خطير: ألوبيورينول مع أزاثيوبرين أو ميركابتوبيورين",
       "Allopurinol blocks their breakdown, raising toxicity (bone marrow suppression). The label advises a large dose reduction.",
       "الألوبيورينول يمنع تكسيرهما فيزيد السمية (هبوط نخاع العظم). النشرة تنصح بتقليل الجرعة بشدة.",
       "LBL_AZATHIOPRINE"),
    _r("enzyme_inducer_contraceptive", "major", ENZYME_INDUCERS, HORMONAL_CONTRACEPTIVES,
       "Contraceptive Failure Risk: Enzyme Inducer + Hormonal Contraceptive",
       "تحذير: فشل منع الحمل (محفز إنزيمات مع حبوب منع الحمل)",
       "Rifampicin and several anticonvulsants lower hormone levels. CDC rates combined hormonal contraceptives as not recommended with these drugs. Advise a non-hormonal or additional method.",
       "الريفامبيسين وبعض أدوية الصرع تقلل الهرمونات. تصنفها CDC غير موصى بها مع الحبوب المركبة. انصح بوسيلة غير هرمونية أو إضافية.",
       "CDC_MEC"),
)


# ---------------------------------------------------------------------------
# Look-alike / sound-alike generic name pairs
# ---------------------------------------------------------------------------
# Tall Man forms exactly as printed in the FDA/ISMP 2023 lists (generic names only,
# discontinued US products and brand names omitted). Each tuple is one confusable
# pair; the engine treats a pair as symmetric.
LASA_SOURCE_IDS: tuple[str, ...] = ("ISMP_TALLMAN", "FDA_NAME_DIFF")

LASA_PAIRS: tuple[tuple[str, str], ...] = (
    ("buPROPion", "busPIRone"), ("CARBOplatin", "CISplatin"), ("chlorproMAZINE", "chlorproPAMIDE"),
    ("clomiPHENE", "clomiPRAMINE"), ("cycloSERINE", "cycloSPORINE"), ("DAUNOrubicin", "DOXOrubicin"),
    ("dimenhyDRINATE", "diphenhydrAMINE"), ("DOBUTamine", "DOPamine"), ("glipiZIDE", "glyBURIDE"),
    ("hydrALAZINE", "HYDROmorphone"), ("hydrALAZINE", "hydrOXYzine"), ("HYDROmorphone", "hydrOXYzine"),
    ("medroxyPROGESTERone", "methylPREDNISolone"), ("medroxyPROGESTERone", "methylTESTOSTERone"),
    ("methylPREDNISolone", "methylTESTOSTERone"), ("niCARdipine", "NIFEdipine"),
    ("prednisoLONE", "predniSONE"), ("risperiDONE", "rOPINIRole"), ("traMADol", "traZODone"),
    ("vinBLAStine", "vinCRIStine"), ("sulfADIAZINE", "sulfaSALAzine"),
    ("ALPRAZolam", "clonazePAM"), ("ALPRAZolam", "LORazepam"), ("clonazePAM", "LORazepam"),
    ("aMILoride", "amLODIPine"), ("ARIPiprazole", "RABEprazole"), ("azaCITIDine", "azaTHIOprine"),
    ("BUPivacaine", "ROPivacaine"), ("carBAMazepine", "OXcarbazepine"),
    ("ceFAZolin", "cefoTEtan"), ("ceFAZolin", "cefOXitin"), ("ceFAZolin", "cefTAZidime"), ("ceFAZolin", "cefTRIAXone"),
    ("cefoTEtan", "cefOXitin"), ("cefoTEtan", "cefTAZidime"), ("cefoTEtan", "cefTRIAXone"),
    ("cefOXitin", "cefTAZidime"), ("cefOXitin", "cefTRIAXone"), ("cefTAZidime", "cefTRIAXone"),
    ("chlordiazePOXIDE", "chlorproMAZINE"), ("cloBAZam", "clonazePAM"), ("clonazePAM", "cloNIDine"),
    ("clonazePAM", "cloZAPine"), ("cloNIDine", "cloZAPine"), ("cycloPHOSphamide", "cycloSERINE"),
    ("cycloPHOSphamide", "cycloSPORINE"), ("DACTINomycin", "DAPTOmycin"), ("dexAMETHasone", "dexmedeTOMIDine"),
    ("diazePAM", "dilTIAZem"), ("DOCEtaxel", "PACLitaxel"), ("DOXOrubicin", "IDArubicin"),
    ("droNABinol", "droPERidol"), ("DULoxetine", "FLUoxetine"), ("DULoxetine", "PARoxetine"),
    ("FLUoxetine", "PARoxetine"), ("ePHEDrine", "EPINEPHrine"), ("epiRUBicin", "eriBULin"),
    ("fentaNYL", "SUFentanil"), ("ALfentanil", "fentaNYL"), ("ALfentanil", "SUFentanil"),
    ("flavoxATE", "fluvoxaMINE"), ("fluPHENAZine", "fluvoxaMINE"), ("guaiFENesin", "guanFACINE"),
    ("hydrALAZINE", "hydroCHLOROthiazide"), ("hydroCHLOROthiazide", "hydrOXYzine"),
    ("HYDROcodone", "oxyCODONE"), ("HYDROmorphone", "morphine"), ("HYDROmorphone", "oxyMORphone"),
    ("HYDROXYprogesterone", "medroxyPROGESTERone"), ("IDArubicin", "idaruCIZUmab"), ("inFLIXimab", "riTUXimab"),
    ("ISOtretinoin", "tretinoin"), ("lamiVUDine", "lamoTRIgine"), ("levETIRAcetam", "levOCARNitine"),
    ("levETIRAcetam", "levoFLOXacin"), ("LEVOleucovorin", "leucovorin"), ("metFORMIN", "metroNIDAZOLE"),
    ("methazolAMIDE", "methIMAzole"), ("methazolAMIDE", "metOLazone"), ("methIMAzole", "metOLazone"),
    ("metyraPONE", "metyroSINE"), ("miFEPRIStone", "miSOPROStol"), ("mitoMYcin", "mitoXANTRONE"),
    ("niCARdipine", "niMODipine"), ("NIFEdipine", "niMODipine"), ("OLANZapine", "QUEtiapine"),
    ("oxyBUTYnin", "oxyCODONE"), ("oxyBUTYnin", "oxyMORphone"), ("oxyCODONE", "oxyMORphone"),
    ("PAZOPanib", "PONATinib"), ("PEMEtrexed", "PRALAtrexate"), ("penicillAMINE", "penicillin"),
    ("PENTobarbital", "PHENobarbital"), ("PHYSostigmine", "pyRIDostigmine"), ("quiNIDine", "quiNINE"),
    ("rifAMPin", "rifAXIMin"), ("romiDEPsin", "romiPLOStim"), ("sAXagliptin", "SITagliptin"),
    ("SITagliptin", "SUMAtriptan"), ("SUMAtriptan", "ZOLMitriptan"), ("SORAfenib", "SUNItinib"),
    ("tiaGABine", "tiZANidine"), ("valACYclovir", "valGANciclovir"),
)


# ---------------------------------------------------------------------------
# Allergy classes
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class AllergyClass:
    class_id: str
    keywords: tuple[str, ...]
    drugs: frozenset[str]
    label_en: str
    label_ar: str
    source_ids: tuple[str, ...]


ALLERGY_CLASSES: tuple[AllergyClass, ...] = (
    AllergyClass("penicillin",
                 ("penicillin", "amoxicillin", "ampicillin", "beta-lactam", "beta lactam", "بنسلين", "بنسيلين", "أموكسيسيلين", "اموكسيسيلين"),
                 frozenset({"amoxicillin", "ampicillin", "penicillin", "penicillin v", "penicillin g", "piperacillin", "flucloxacillin", "oxacillin", "clavulanic acid", "benzathine penicillin"}),
                 "Penicillin Allergy", "حساسية البنسلين", ("JACI_DRUG_ALLERGY_2022", "DAILYMED")),
    AllergyClass("cephalosporin", ("cephalosporin", "سيفالوسبورين"),
                 frozenset({"ceftriaxone", "cefixime", "cefuroxime", "cephalexin", "cefotaxime", "cefazolin", "cefadroxil", "cefdinir", "cefepime", "cefaclor", "cefpodoxime", "ceftazidime", "cefprozil"}),
                 "Cephalosporin Allergy", "حساسية السيفالوسبورين", ("JACI_DRUG_ALLERGY_2022",)),
    AllergyClass("sulfonamide_antibiotic", ("sulfa", "sulfonamide", "سلفا", "سلفوناميد"),
                 frozenset({"sulfamethoxazole", "sulfasalazine", "sulfadiazine", "trimethoprim"}),
                 "Sulfa Allergy", "حساسية السلفا", ("JACI_DRUG_ALLERGY_2022", "DAILYMED")),
    AllergyClass("nsaid", ("aspirin", "nsaid", "ibuprofen", "diclofenac", "أسبرين", "اسبرين", "مسكن", "مضادات الالتهاب"),
                 NSAIDS,
                 "Aspirin / NSAID Allergy", "حساسية الأسبرين / المسكنات", ("JACI_DRUG_ALLERGY_2022", "DAILYMED")),
    AllergyClass("macrolide", ("macrolide", "azithromycin", "erythromycin", "ماكروليد", "أزيثرومايسين", "ازيثرومايسين"),
                 frozenset({"azithromycin", "clarithromycin", "erythromycin"}),
                 "Macrolide Allergy", "حساسية الماكروليد", ("DAILYMED",)),
    AllergyClass("fluoroquinolone", ("quinolone", "fluoroquinolone", "ciprofloxacin", "كينولون"),
                 FLUOROQUINOLONES,
                 "Fluoroquinolone Allergy", "حساسية الكينولون", ("LBL_CIPROFLOXACIN",)),
    AllergyClass("tetracycline", ("tetracycline", "doxycycline", "تتراسيكلين", "دوكسيسيكلين"),
                 frozenset({"doxycycline", "tetracycline", "minocycline"}),
                 "Tetracycline Allergy", "حساسية التتراسيكلين", ("LBL_DOXYCYCLINE",)),
    AllergyClass("opioid", ("opioid", "codeine", "morphine", "كودين", "مورفين"),
                 OPIOIDS,
                 "Opioid Allergy", "حساسية الأفيونات", ("DAILYMED",)),
    AllergyClass("ace_inhibitor", ("ace inhibitor", "ace-inhibitor", "angioedema", "enalapril", "مثبط الايس", "وذمة وعائية"),
                 ACE_INHIBITORS,
                 "ACE Inhibitor Angioedema / Allergy", "حساسية أو وذمة وعائية من مثبطات ACE", ("LBL_ENALAPRIL",)),
    AllergyClass("statin", ("statin", "ستاتين"),
                 STATINS,
                 "Statin Allergy", "حساسية الستاتين", ("LBL_ATORVASTATIN",)),
)


@dataclass(frozen=True)
class AllergyCrossRule:
    rule_id: str
    keywords: tuple[str, ...]
    drugs: frozenset[str]
    level: str
    title_en: str
    title_ar: str
    detail_en: str
    detail_ar: str
    source_ids: tuple[str, ...]


ALLERGY_CROSS_RULES: tuple[AllergyCrossRule, ...] = (
    AllergyCrossRule(
        "penicillin_cephalosporin_cross",
        ALLERGY_CLASSES[0].keywords,
        ALLERGY_CLASSES[1].drugs,
        "moderate",
        "Cross-Reactivity: Penicillin Allergy + Cephalosporin",
        "تنبيه تحسس متقاطع: حساسية البنسلين مع سيفالوسبورين",
        "Cross-reactivity is low for most cephalosporins but real, and higher with an identical side chain (for example cefaclor, cephalexin, cefadroxil). Confirm the reaction history with the prescriber.",
        "التحسس المتقاطع منخفض مع أغلب السيفالوسبورينات لكنه وارد، ويزيد مع التشابه في التركيب (مثل سيفاكلور وسيفالكسين). راجع تاريخ التفاعل مع الطبيب.",
        ("JACI_DRUG_ALLERGY_2022",),
    ),
)

# Words that mean "no allergy": a token containing one of these never matches a drug.
ALLERGY_NEGATIONS: tuple[str, ...] = (
    "no known", "nkda", "nka", "none", "no allerg", "not allergic", "denies", "without", "negative", "n/a",
    "لا يوجد", "لا توجد", "لا حساسية", "مفيش", "ما عندوش", "بدون", "ليس لديه", "ليس لديها", "لا يعاني",
)


# ---------------------------------------------------------------------------
# Chronic conditions and special populations
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ChronicRule:
    rule_id: str
    keywords: tuple[str, ...]
    drugs: frozenset[str]
    level: str
    title_en: str
    title_ar: str
    detail_en: str
    detail_ar: str
    source_ids: tuple[str, ...]


_PREGNANCY_KW = ("pregnancy", "pregnant", "حمل", "حامل")

CHRONIC_RULES: tuple[ChronicRule, ...] = (
    ChronicRule("ulcer", ("ulcer", "peptic", "gastritis", "قرحة", "المعدة"), NSAIDS | SYSTEMIC_STEROIDS, "moderate",
                "Chronic Condition Alert: Peptic Ulcer", "تنبيه حالة مزمنة: قرحة المعدة",
                "NSAIDs and systemic steroids can trigger GI irritation or bleeding in patients with ulcer history.",
                "المسكنات ومضادات الالتهاب أو الكورتيزون قد تسبب تهيجاً أو نزيفاً لمرضى قرحة المعدة.",
                ("DAILYMED",)),
    ChronicRule("asthma", ("asthma", "ربو", "حساسية صدر"), NSAIDS | {"propranolol", "carvedilol", "nadolol", "timolol", "sotalol"}, "moderate",
                "Chronic Condition Alert: Asthma", "تنبيه حالة مزمنة: الربو",
                "NSAIDs/aspirin or non-selective beta-blockers may provoke bronchospasm in asthmatic patients.",
                "الأسبرين/المسكنات أو حاصرات بيتا غير الانتقائية قد تسبب ضيقاً في الشعب الهوائية لمرضى الربو.",
                ("DAILYMED",)),
    ChronicRule("renal", ("kidney", "renal", "ckd", "كلى", "كلوي", "فشل كلوي"), NSAIDS | {"metformin", "gentamicin", "amikacin", "lithium", "colchicine"}, "moderate",
                "Chronic Condition Alert: Renal Impairment", "تنبيه حالة مزمنة: قصور الكلى",
                "Verify renal dosing or avoid nephrotoxic NSAIDs / metformin / aminoglycosides in patients with kidney disease.",
                "يرجى مراجعة الجرعة الكلوية وتجنب المسكنات (NSAIDs) أو الميتفورمين أو الأمينوجليكوسيدات حسب كفاءة الكلى.",
                ("DAILYMED",)),
    ChronicRule("diabetes", ("diabetes", "diabetic", "سكر", "السكري"), SYSTEMIC_STEROIDS | FLUOROQUINOLONES, "moderate",
                "Chronic Condition Alert: Diabetes", "تنبيه حالة مزمنة: مرض السكري",
                "Systemic corticosteroids raise blood glucose, and fluoroquinolones can cause severe low or high blood sugar.",
                "الكورتيزون الجهازي يرفع سكر الدم، والكينولونات قد تسبب هبوطاً أو ارتفاعاً شديداً في السكر.",
                ("LBL_CIPROFLOXACIN", "DAILYMED")),
    ChronicRule("hypertension", ("hypertension", "htn", "blood pressure", "ضغط", "الضغط"),
                frozenset({"pseudoephedrine", "phenylephrine", "oxymetazoline", "xylometazoline"}) | NSAIDS_NON_ASPIRIN | SYSTEMIC_STEROIDS,
                "moderate",
                "Chronic Condition Alert: Hypertension", "تنبيه حالة مزمنة: ارتفاع ضغط الدم",
                "Decongestants (e.g. pseudoephedrine) and NSAIDs can raise blood pressure and blunt antihypertensives.",
                "مضادات الاحتقان (مثل السودوإيفيدرين) والمسكنات قد ترفع ضغط الدم وتقلل فاعلية علاجه.",
                ("FDA_NSAID_CV", "DAILYMED")),
    ChronicRule("heart_failure", ("heart failure", "chf", "cardiac failure", "فشل القلب", "قصور القلب", "فشل قلب"),
                NSAIDS_NON_ASPIRIN | {"pioglitazone", "verapamil", "diltiazem", "cilostazol"}, "major",
                "Chronic Condition Alert: Heart Failure", "تنبيه حالة مزمنة: فشل القلب",
                "NSAIDs cause fluid retention and can worsen heart failure. Pioglitazone carries a boxed warning for heart failure. Verapamil and diltiazem can worsen reduced pumping function.",
                "المسكنات تسبب احتباس سوائل وقد تزيد فشل القلب. البيوجليتازون عليه تحذير مشدد. الفيراباميل والديلتيازيم قد يضعفان عضلة القلب.",
                ("FDA_NSAID_CV", "LBL_PIOGLITAZONE", "LBL_VERAPAMIL")),
    ChronicRule("g6pd", ("g6pd", "favism", "نقص انزيم", "فول", "انيميا الفول", "أنيميا الفول"),
                frozenset({"primaquine", "dapsone", "nitrofurantoin", "methylene blue", "rasburicase", "tafenoquine", "pegloticase", "sulfasalazine"}),
                "major",
                "Chronic Condition Alert: G6PD Deficiency", "تنبيه حالة مزمنة: نقص إنزيم G6PD",
                "Can trigger hemolytic anemia in G6PD deficiency (common in Egypt). Avoid or confirm with the prescriber.",
                "قد يسبب انحلالاً حاداً في الدم لمرضى نقص G6PD (شائع في مصر). يُنصح بالتجنب أو مراجعة الطبيب.",
                ("CPIC_G6PD",)),
    ChronicRule("epilepsy", ("epilepsy", "seizure", "صرع", "تشنج"), {"tramadol", "bupropion"} | FLUOROQUINOLONES, "moderate",
                "Chronic Condition Alert: Epilepsy / Seizures", "تنبيه حالة مزمنة: الصرع",
                "These drugs can lower the seizure threshold. Check with the prescriber.",
                "هذه الأدوية قد تقلل عتبة التشنج. راجع الطبيب.",
                ("DAILYMED", "LBL_CIPROFLOXACIN")),
    ChronicRule("liver", ("liver", "hepatic", "cirrhosis", "hepatitis", "كبد", "تليف", "فيروس سي"),
                {"methotrexate", "ketoconazole", "amiodarone", "isoniazid", "valproic acid", "leflunomide", "paracetamol"}, "moderate",
                "Chronic Condition Alert: Liver Disease", "تنبيه حالة مزمنة: أمراض الكبد",
                "These drugs are hepatotoxic or need dose adjustment in liver disease. Paracetamol needs a lower daily maximum. Confirm with the prescriber.",
                "هذه الأدوية سامة للكبد أو تحتاج تعديل الجرعة. الباراسيتامول يحتاج حداً يومياً أقل. راجع الطبيب.",
                ("DAILYMED",)),
    ChronicRule("gout", ("gout", "نقرس", "حمض اليوريك"), THIAZIDES | LOOP_DIURETICS | {"aspirin"}, "minor",
                "Chronic Condition Alert: Gout", "تنبيه حالة مزمنة: النقرس",
                "Diuretics and aspirin can raise uric acid and trigger gout attacks.",
                "مدرات البول والأسبرين قد ترفع حمض اليوريك وتسبب نوبات نقرس.",
                ("DAILYMED",)),
    ChronicRule("glaucoma", ("glaucoma", "جلوكوما", "مياه زرقاء", "المياه الزرقاء"),
                {"atropine", "hyoscine", "scopolamine", "oxybutynin", "diphenhydramine", "amitriptyline", "chlorpheniramine"}, "moderate",
                "Chronic Condition Alert: Glaucoma", "تنبيه حالة مزمنة: الجلوكوما",
                "Anticholinergic drugs can precipitate an attack in angle-closure glaucoma.",
                "الأدوية المضادة للكولين قد تسبب نوبة في جلوكوما انغلاق الزاوية.",
                ("DAILYMED",)),
    ChronicRule("bph", ("bph", "prostate", "urinary retention", "بروستاتا", "احتباس بول", "تضخم البروستاتا"),
                {"pseudoephedrine", "phenylephrine", "oxybutynin", "diphenhydramine", "hyoscine", "amitriptyline", "chlorpheniramine"}, "moderate",
                "Chronic Condition Alert: Prostate Enlargement / Urinary Retention", "تنبيه حالة مزمنة: تضخم البروستاتا / احتباس البول",
                "Decongestants and anticholinergics can worsen urinary retention.",
                "مضادات الاحتقان والأدوية المضادة للكولين قد تزيد احتباس البول.",
                ("DAILYMED",)),
    # Pregnancy, graded. Contraindicated list first, then drugs where the FDA softened its stance.
    ChronicRule("pregnancy_contraindicated", _PREGNANCY_KW,
                frozenset({"warfarin", "methotrexate", "isotretinoin", "misoprostol", "valproic acid", "leflunomide", "mycophenolate", "ribavirin", "thalidomide"}) | ACE_ARBS,
                "contraindicated",
                "Critical Alert: Pregnancy Precaution", "تحذير حرج: الحمل",
                "Known fetal toxicity or teratogenicity (boxed warnings for ACEi/ARB, isotretinoin, misoprostol, leflunomide and methotrexate). Do not dispense without the prescriber.",
                "سمية معروفة للجنين أو تشوهات (تحذيرات مشددة لأدوية الضغط ACEi/ARB والأيزوتريتينوين والميزوبروستول وغيرها). لا يُصرف دون الطبيب.",
                ("LBL_ENALAPRIL", "LBL_MISOPROSTOL", "LBL_ISOTRETINOIN", "LBL_LEFLUNOMIDE", "LBL_WARFARIN")),
    ChronicRule("pregnancy_nsaid", _PREGNANCY_KW, NSAIDS_NON_ASPIRIN, "major",
                "Pregnancy Alert: NSAID", "تنبيه الحمل: مسكن مضاد للالتهاب",
                "FDA advises avoiding NSAIDs from 20 weeks of pregnancy (low amniotic fluid, fetal kidney problems). Earlier use only if clearly needed. Confirm the stage of pregnancy.",
                "توصي FDA بتجنب المسكنات بدءاً من الأسبوع 20 من الحمل (قلة السائل الأمنيوسي ومشاكل كلى الجنين). قبل ذلك عند الضرورة فقط. تأكد من مرحلة الحمل.",
                ("FDA_NSAID_PREGNANCY",)),
    ChronicRule("pregnancy_statin", _PREGNANCY_KW, STATINS, "moderate",
                "Pregnancy Alert: Statin", "تنبيه الحمل: ستاتين",
                "In 2021 FDA removed the contraindication but still advises most pregnant patients to stop statins. Check with the prescriber.",
                "في 2021 ألغت FDA المنع المطلق لكنها ما زالت تنصح أغلب الحوامل بإيقاف الستاتين. راجع الطبيب.",
                ("FDA_STATIN_PREGNANCY",)),
    ChronicRule("pregnancy_caution", _PREGNANCY_KW,
                FLUOROQUINOLONES | {"doxycycline", "tetracycline", "minocycline", "carbamazepine", "phenytoin", "lithium", "fluconazole"}, "moderate",
                "Pregnancy Alert: Use Only If Needed", "تنبيه الحمل: يُستخدم عند الضرورة فقط",
                "Tetracyclines, fluoroquinolones, some anticonvulsants, lithium and high-dose fluconazole carry fetal risk. Verify safety before dispensing.",
                "التتراسيكلين والكينولونات وبعض أدوية الصرع والليثيوم والفلوكونازول بجرعة عالية فيها خطر على الجنين. تحقق من الأمان قبل الصرف.",
                ("LBL_DOXYCYCLINE", "LBL_CIPROFLOXACIN", "LBL_TEGRETOL", "LBL_LITHIUM")),
)
