"""Unique payroll bonus per employee+month; idempotency_keys table.

Revision ID: 0005_bonus_unique_idempotency
Revises: 0004_one_open_shift_rota_guard

Upgrade refuses to run (and changes nothing, deletes nothing) if payroll_bonuses already has two rows for
the same employee and month; the error names them so the owner can merge them by hand first.
Rollback: `alembic downgrade 0004_one_open_shift_rota_guard` drops the unique index and the idempotency table
(stored bonuses are untouched; replay protection is lost).
"""
from alembic import op
import sqlalchemy as sa

revision = "0005_bonus_unique_idempotency"
down_revision = "0004_one_open_shift_rota_guard"
branch_labels = None
depends_on = None

INDEX = "uq_payroll_bonus_user_month"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    if "payroll_bonuses" in tables and not any(i["name"] == INDEX for i in insp.get_indexes("payroll_bonuses")):
        dups = bind.execute(sa.text(
            "SELECT user_id, month, COUNT(*) FROM payroll_bonuses GROUP BY user_id, month HAVING COUNT(*) > 1"
        )).fetchall()
        if dups:
            groups = ", ".join(f"user {u} month {m} ({n} rows)" for u, m, n in dups)
            raise RuntimeError(
                "Migration 0005 aborted, nothing was changed: payroll_bonuses has duplicate rows for the same "
                f"employee and month: {groups}. Keep one row per employee and month (merge amounts by hand), then run it again."
            )
        op.create_index(INDEX, "payroll_bonuses", ["user_id", "month"], unique=True)
    if "idempotency_keys" not in tables:
        op.create_table(
            "idempotency_keys",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("user_id", sa.Integer, nullable=False),
            sa.Column("key", sa.String(120), nullable=False),
            sa.Column("method", sa.String(8)),
            sa.Column("path", sa.String(200), nullable=False),
            sa.Column("body_hash", sa.String(64), nullable=False),
            sa.Column("status_code", sa.Integer),
            sa.Column("response_body", sa.Text),
            sa.Column("content_type", sa.String(80)),
            sa.Column("created_at", sa.DateTime),
            sa.Column("expires_at", sa.DateTime, nullable=False),
        )
        op.create_index("ix_idempotency_keys_id", "idempotency_keys", ["id"])
        op.create_index("ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"])
        op.create_index("uq_idempotency_user_key", "idempotency_keys", ["user_id", "key"], unique=True)


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "idempotency_keys" in insp.get_table_names():
        op.drop_table("idempotency_keys")
    if "payroll_bonuses" in insp.get_table_names() and any(i["name"] == INDEX for i in insp.get_indexes("payroll_bonuses")):
        op.drop_index(INDEX, table_name="payroll_bonuses")
