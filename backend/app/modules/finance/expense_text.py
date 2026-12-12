"""The demo expenses' descriptions, in the language the screen is in.

Same shape as the medicine categories: one map, keyed by the exact English string the seed writes, and a migration
that rewrites only rows that still hold that exact string. An expense a pharmacy typed itself - its own rent note,
its own wording for the electricity bill - is never matched, because the comparison is the whole value.

Digits follow the app's rule: a medicine strength inside a name stays Latin ("20"), because that is how the pack is
read, while dates, money and counts go through the shared formatters.
"""

EXPENSE_TEXT_AR = {
    "Main Branch Monthly Rent - Nasr City": "إيجار الفرع الرئيسي الشهري - مدينة نصر",
    "Electricity, Refrigeration & Internet": "كهرباء وتبريد وإنترنت",
    "Pharmacists & Staff Payroll Advance": "سلفة مرتبات الصيادلة والموظفين",
    "Cold-chain Vaccine Fridge Calibration": "معايرة تلاجة تطعيمات سلسلة التبريد",
}


def expense_text(description: str) -> str:
    """The Arabic wording for a seeded description, or the value unchanged."""
    return EXPENSE_TEXT_AR.get(description, description)
