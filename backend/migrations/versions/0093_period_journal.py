"""The table a closed month's journal is frozen into (#1889, #2154, #2230).

PR1 of the month freeze: the table and its audit log are created here and written by
`scripts/backfill_period_journal.py`; nothing reads them yet, so this revision changes no figure and no report.

`period_journal_entries` keeps one row per journal entry of a month, stored as the ledger computed it at the moment the
month was frozen. `period_journal_backfill_log` keeps one row per run of the backfill script and one per month it looked
at, so a freeze can be audited after the fact: what was stored at closing, what the data computed to at freeze time,
and the difference between them.

Idempotent: an existing table or index is left alone.
Rollback: `alembic downgrade 0092_merge_return_heads` drops both tables.
"""
from alembic import op
import sqlalchemy as sa

# chained onto main's head 0092_merge_return_heads at merge time: the two 0091 branches had to be joined first
revision = "0093_period_journal"
down_revision = "0092_merge_return_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "period_journal_entries" not in tables:
        op.create_table(
            "period_journal_entries",
            sa.Column("month", sa.String(7), primary_key=True),  # "2026-11"
            sa.Column("seq", sa.Integer(), primary_key=True),  # the entry's place inside the month
            sa.Column("entry_date", sa.Date(), nullable=False),
            sa.Column("source", sa.String(32), nullable=True, server_default=""),  # sales, purchases, expenses, ...
            sa.Column("memo", sa.String(255), nullable=True, server_default=""),
            sa.Column("lines", sa.Text(), nullable=True, server_default=""),  # JSON: [[account, debit, credit], ...]
            sa.Column("basis", sa.String(16), nullable=False, server_default="closed"),  # closed | backfilled
        )
    if "period_journal_backfill_log" not in tables:
        op.create_table(
            "period_journal_backfill_log",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_id", sa.String(36), nullable=False),
            sa.Column("run_at", sa.DateTime(), nullable=False),
            sa.Column("month", sa.String(7), nullable=True),  # empty on the run header
            sa.Column("action", sa.String(16), nullable=False),  # run | froze | skipped | difference
            sa.Column("entry_count", sa.Integer(), nullable=True),
            sa.Column("stored_summary", sa.Text(), nullable=True, server_default=""),
            sa.Column("computed_summary", sa.Text(), nullable=True, server_default=""),
            sa.Column("difference", sa.Text(), nullable=True, server_default=""),
            sa.Column("note", sa.String(255), nullable=True, server_default=""),
        )
        op.create_index("ix_period_journal_backfill_log_run_id", "period_journal_backfill_log", ["run_id"])


def downgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "period_journal_backfill_log" in tables:
        op.drop_table("period_journal_backfill_log")
    if "period_journal_entries" in tables:
        op.drop_table("period_journal_entries")
