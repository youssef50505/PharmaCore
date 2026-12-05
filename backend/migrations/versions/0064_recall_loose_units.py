"""Recall items carry loose tablets.

Revision ID: 0064_recall_loose_units
Revises: 0063_held_invoices
Create Date: 2026-12-05

A recall item counted whole units only. A customer who returns part of a box into a quarantined lot brings tablets
back, not boxes, and there was nowhere to record them: the tablets were added to `quantity`, a box count, so a lot
of 8 boxes with 20 tablets returned read as 28 units. The column keeps the tablet part separate, the way the rest of
the recall screen already separates boxes from loose tablets. Existing rows start at zero, which is what they meant.
Rollback: `alembic downgrade 0063_held_invoices` drops the column.
"""
from alembic import op
import sqlalchemy as sa

revision = "0064_recall_loose_units"
down_revision = "0063_held_invoices"
branch_labels = None
depends_on = None


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    if "batch_recall_items" not in set(sa.inspect(bind).get_table_names()):
        return
    if "loose_units" in _columns(bind, "batch_recall_items"):
        return
    op.add_column("batch_recall_items", sa.Column("loose_units", sa.Integer, nullable=False, server_default="0"))


def downgrade() -> None:
    bind = op.get_bind()
    if "batch_recall_items" in set(sa.inspect(bind).get_table_names()) and "loose_units" in _columns(bind, "batch_recall_items"):
        op.drop_column("batch_recall_items", "loose_units")
