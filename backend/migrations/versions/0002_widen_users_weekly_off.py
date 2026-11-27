"""Widen users.weekly_off from 40 to 120 characters.

Revision ID: 0002_widen_users_weekly_off
Revises: 0001_baseline
Create Date: 2026-11-27

The rota weekly-off sync writes full day names joined by commas
("Monday,Tuesday,Wednesday,Thursday,Saturday,Sunday"), which passes 40
characters as soon as an employee has four or more free days. SQLite never
enforced the length; PostgreSQL rejects the write with
StringDataRightTruncation. 120 characters fits the worst case (seven full
day names plus commas = 68) with room to spare.
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_widen_users_weekly_off"
down_revision = "0001_baseline"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # batch mode: sqlite recreates the table, postgres emits a plain ALTER COLUMN
    with op.batch_alter_table("users") as bop:
        bop.alter_column("weekly_off", type_=sa.String(120), existing_type=sa.String(40))


def downgrade() -> None:
    with op.batch_alter_table("users") as bop:
        bop.alter_column("weekly_off", type_=sa.String(40), existing_type=sa.String(120))
