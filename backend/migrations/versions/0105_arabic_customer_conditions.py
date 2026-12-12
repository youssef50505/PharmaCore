"""The demo customers' allergies and chronic conditions read Arabic.

`Aspirin / NSAIDs sensitivity`, `Type 2 Diabetes (Glucophage, Lantus)` and the rest were seeded in English, so the
patient's card mixed Arabic labels with English values. The seed now writes the Arabic wording
(`app/modules/customers/customer_text.py`), and this rewrites the rows that already exist.

Only the exact seed strings move, and only in the two columns that hold them. A condition a pharmacist typed for a
real patient stays untouched, including a shorter one for the same illness: `Diabetes` is not
`Type 2 Diabetes (Glucophage, Lantus)`.

Idempotent: a second run finds no row holding the English value and changes nothing.
Rollback: the reverse map, same exact-match rule.
"""
from alembic import op
import sqlalchemy as sa

revision = "0105_arabic_customer_conditions"
down_revision = "0104_arabic_expense_descriptions"
branch_labels = None
depends_on = None

ALLERGIES = {
    "Penicillin": "بنسلين",
    "Aspirin / NSAIDs sensitivity": "حساسية من الأسبرين ومضادات الالتهاب",
    "Sulfonamides": "سلفا",
    "None reported": "لا توجد حساسية معروفة",
    "None": "لا توجد حساسية معروفة",
}

CONDITIONS = {
    "Type 2 Diabetes (Glucophage, Lantus)": "سكر نوع ٢ (جلوكوفاج، لانتوس)",
    "High Cholesterol (Lipitor 20mg)": "كوليسترول عالي (ليبيتور 20 مجم)",
    "GERD": "ارتجاع المرئ",
    "Seasonal Asthma": "ربو موسمي",
    "Hypertension (Concor 5mg)": "ضغط عالي (كونكور 5 مجم)",
}


def _apply(column, pairs):
    conn = op.get_bind()
    for old, new in pairs:
        conn.execute(
            sa.text(f"UPDATE customers SET {column} = :new WHERE {column} = :old"),
            {"new": new, "old": old},
        )


def upgrade():
    _apply("allergies", ALLERGIES.items())
    _apply("chronic_conditions", CONDITIONS.items())


def downgrade():
    _apply("allergies", ((ar, en) for en, ar in ALLERGIES.items()))
    _apply("chronic_conditions", ((ar, en) for en, ar in CONDITIONS.items()))
