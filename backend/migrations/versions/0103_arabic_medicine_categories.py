"""medicine categories in Arabic

The seed wrote the category in English ("Analgesics"), so an Arabic screen showed English in the filter, the table
and the form. This rewrites only the rows that still hold one of the canonical English names, exactly; a category a
pharmacy typed itself is left untouched, and so is any row whose name differs even by case.

Revision ID: 0103_arabic_medicine_categories
Revises: 0100_return_request_value
"""
from alembic import op

revision = '0103_arabic_medicine_categories'
down_revision = '0102_notification_unread_unique'
branch_labels = None
depends_on = None

# Kept inline on purpose: a migration must keep meaning the same thing even if the app's list changes later.
PAIRS = [
    ("Analgesics", "مسكنات"),
    ("Antibiotics", "مضادات حيوية"),
    ("Cardiovascular", "القلب والأوعية"),
    ("Diabetes", "السكري"),
    ("Gastrointestinal", "الجهاز الهضمي"),
    ("Respiratory", "الجهاز التنفسي"),
    ("Anticoagulants", "مضادات التخثر"),
    ("Cold & Flu", "البرد والإنفلونزا"),
    ("Vitamins", "فيتامينات ومكملات"),
    ("Allergy", "الحساسية"),
    ("Topical", "موضعي"),
    ("First Aid", "إسعافات أولية"),
    ("Cosmetics", "مستحضرات تجميل"),
    ("General", "عام"),
]


def upgrade() -> None:
    for en, ar in PAIRS:
        op.execute(
            "UPDATE medicines SET category = '%s' WHERE category = '%s'" % (ar.replace("'", "''"), en.replace("'", "''"))
        )


def downgrade() -> None:
    for en, ar in PAIRS:
        op.execute(
            "UPDATE medicines SET category = '%s' WHERE category = '%s'" % (en.replace("'", "''"), ar.replace("'", "''"))
        )
