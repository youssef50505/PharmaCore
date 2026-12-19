"""The demo customers' allergies and chronic conditions, in the language the screen is in.

One map per column, keyed by the exact English string the seed writes. The migration matches whole values only, so a
condition or allergy a pharmacy wrote for its own patient is never rewritten: "Diabetes" typed by a pharmacist is not
the seed's "Type 2 Diabetes (Glucophage, Lantus)".

A medicine name inside a condition keeps its Latin strength ("Lipitor 20mg"), because that is how the box is read.
"""

ALLERGY_AR = {
    "Penicillin": "بنسلين",
    "Aspirin / NSAIDs sensitivity": "حساسية من الأسبرين ومضادات الالتهاب",
    "Sulfonamides": "سلفا",
    "None reported": "لا توجد حساسية معروفة",
    "None": "لا توجد حساسية معروفة",
}

CONDITION_AR = {
    "Type 2 Diabetes (Glucophage, Lantus)": "سكر نوع ٢ (جلوكوفاج، لانتوس)",
    "High Cholesterol (Lipitor 20mg)": "كوليسترول عالي (ليبيتور 20 مجم)",
    "GERD": "ارتجاع المرئ",
    "Seasonal Asthma": "ربو موسمي",
    "Hypertension (Concor 5mg)": "ضغط عالي (كونكور 5 مجم)",
}


def allergy_text(value: str) -> str:
    return ALLERGY_AR.get(value, value)


def condition_text(value: str) -> str:
    return CONDITION_AR.get(value, value)
