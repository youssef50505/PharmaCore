"""The one place that maps a medicine category's stored name to what a person reads.

Categories are free text on the medicine row, and the seed wrote them in English ("Analgesics"), so an Arabic UI
showed English in the filter, the table and the form. The Arabic names live here so the seed, the migration and the
screen all read from the same list, and so a pharmacy can be given a different word for one of them by editing one
line.
"""

# Canonical English name -> Arabic name. Only these exact strings are ever rewritten; a category a pharmacy typed
# itself is left alone.
CATEGORY_AR: dict[str, str] = {
    "Analgesics": "مسكنات",
    "Antibiotics": "مضادات حيوية",
    "Cardiovascular": "القلب والأوعية",
    "Diabetes": "السكري",
    "Gastrointestinal": "الجهاز الهضمي",
    "Respiratory": "الجهاز التنفسي",
    "Anticoagulants": "مضادات التخثر",
    "Cold & Flu": "البرد والإنفلونزا",
    "Vitamins": "فيتامينات ومكملات",
    "Allergy": "الحساسية",
    "Topical": "موضعي",
    "First Aid": "إسعافات أولية",
    "Cosmetics": "مستحضرات تجميل",
    "General": "عام",
}

# What the category picker offers, in Arabic.
CATEGORIES_AR: tuple[str, ...] = tuple(CATEGORY_AR.values())


def category_label(value: str | None) -> str | None:
    """The Arabic name for a stored category, or the value unchanged when it is one the pharmacy made up."""
    if not value:
        return value
    return CATEGORY_AR.get(value, value)
