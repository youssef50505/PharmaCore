"""The canonical ingredient groups the interaction rules are written against: lower-case names as produced by split_ingredients, one frozenset per class."""

from dataclasses import dataclass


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
