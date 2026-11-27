"""Baseline: the schema as it was when Alembic was introduced.

Revision ID: 0001_baseline
Revises:
Create Date: 2026-11-27

On an empty database this creates every table (same as the application's own start-up).
On a database that already exists it changes nothing, so run `alembic stamp head` once on
existing installations instead of `upgrade`. Every later schema change is a new revision file.
"""
from alembic import op

from app.core.database import Base
from app import models  # noqa: F401

revision = "0001_baseline"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    raise RuntimeError("The baseline cannot be downgraded. Restore a backup instead.")
