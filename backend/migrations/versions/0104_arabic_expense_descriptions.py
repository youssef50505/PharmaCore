"""The demo expenses' descriptions read Arabic.

`Main Branch Monthly Rent - Nasr City` and its three siblings were written into every new shop's expenses in English,
so an Arabic screen showed an Arabic table with English rows in it. The seed now writes the Arabic wording
(`app/modules/finance/expense_text.py`), and this rewrites the rows that already exist.

Only the exact seed strings move. The match is the whole description, so a pharmacy's own rent note, or its own
wording for the electricity bill, is not in the map and is left exactly as typed.

Chained after `0103_arabic_medicine_categories`, the other data migration in this round: it merges first, and two
revisions off the same parent would leave main with two heads, which stops every shop's upgrade.

Idempotent: a second run finds no row holding the English value and changes nothing.
Rollback: the reverse map, same exact-match rule.
"""
from alembic import op
import sqlalchemy as sa

revision = "0104_arabic_expense_descriptions"
down_revision = "0103_arabic_medicine_categories"
branch_labels = None
depends_on = None

AR = {
    "Main Branch Monthly Rent - Nasr City": "إيجار الفرع الرئيسي الشهري - مدينة نصر",
    "Electricity, Refrigeration & Internet": "كهرباء وتبريد وإنترنت",
    "Pharmacists & Staff Payroll Advance": "سلفة مرتبات الصيادلة والموظفين",
    "Cold-chain Vaccine Fridge Calibration": "معايرة تلاجة تطعيمات سلسلة التبريد",
}


def _apply(pairs):
    conn = op.get_bind()
    for old, new in pairs:
        conn.execute(
            sa.text("UPDATE expenses SET description = :new WHERE description = :old"),
            {"new": new, "old": old},
        )


def upgrade():
    _apply(AR.items())


def downgrade():
    _apply(((ar, en) for en, ar in AR.items()))
