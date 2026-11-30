"""Cash registers: a branch can run several drawers at the same time.

Revision ID: 0039_registers
Revises: 0038_stock_counts
Create Date: 2026-11-30

A branch used to be allowed one open shift, so every figure of the drawer was worked out from the branch and
the shift's time window. A branch with two counters needs two drawers open at once, so the drawer becomes its
own thing:

  * new table `registers` (branch, name, active). Every existing branch gets one called "Main".
  * `shifts.register_id` points at the drawer the shift counts; existing shifts move to their branch's "Main".
  * the one-open-shift guard becomes one open shift per register (partial unique index). A shift written
    without a register keeps the old branch-wide guard, so nothing can double up by accident.
  * `sales.shift_id`, `sale_returns.shift_id` and `customer_payments.shift_id` record which drawer the money
    moved through. Rows written before this revision stay NULL and keep being counted by branch and time
    window exactly as before, so old shifts report the same figures they did.

Nothing is deleted or recomputed. Rollback: `alembic downgrade 0038_stock_counts` drops the columns, puts the
branch-wide guard back and drops `registers`.
"""
from alembic import op
import sqlalchemy as sa

from app.core import db_constraints as dc

revision = "0039_registers"
down_revision = "0038_stock_counts"
branch_labels = None
depends_on = None


def _tables(bind) -> set:
    return set(sa.inspect(bind).get_table_names())


def _columns(bind, table: str) -> set:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def _indexes(bind, table: str) -> set:
    return {i["name"] for i in sa.inspect(bind).get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    if "registers" not in tables:
        op.create_table(
            "registers",
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("branch_id", sa.Integer, sa.ForeignKey("branches.id"), nullable=False),
            sa.Column("name", sa.String(60), nullable=False),
            sa.Column("is_active", sa.Boolean, nullable=False),
            sa.Column("created_at", sa.DateTime),
        )
        op.create_index("ix_registers_id", "registers", ["id"])
        op.create_index("ix_registers_branch_id", "registers", ["branch_id"])
        op.create_index("uq_registers_branch_name", "registers", ["branch_id", "name"], unique=True)

    # one "Main" drawer for every branch that has none yet, so a single-drawer branch opens shifts exactly as before
    reg = sa.table("registers", sa.column("branch_id", sa.Integer), sa.column("name", sa.String),
                   sa.column("is_active", sa.Boolean))
    branches = sa.table("branches", sa.column("id", sa.Integer))
    bind.execute(sa.insert(reg).from_select(
        ["branch_id", "name", "is_active"],
        sa.select(branches.c.id, sa.literal("Main"), sa.literal(True)).where(
            ~sa.exists(sa.select(1).select_from(reg).where(reg.c.branch_id == branches.c.id)))))

    if "register_id" not in _columns(bind, "shifts"):
        # plain column, no FK: SQLite cannot add a foreign key without rebuilding the table, and rebuilding
        # `shifts` would put its partial unique indexes through a copy. The app and the integrity scan keep it honest.
        op.add_column("shifts", sa.Column("register_id", sa.Integer, nullable=True))
        op.create_index("ix_shifts_register_id", "shifts", ["register_id"])
        bind.execute(sa.text(
            "UPDATE shifts SET register_id = ("
            "  SELECT r.id FROM registers r WHERE r.branch_id = shifts.branch_id ORDER BY (r.name <> 'Main'), r.id LIMIT 1"
            ") WHERE register_id IS NULL"))

    if dc.SHIFT_INDEX in _indexes(bind, "shifts"):
        op.drop_index(dc.SHIFT_INDEX, table_name="shifts")
    if dc.REGISTER_SHIFT_INDEX not in _indexes(bind, "shifts"):
        op.create_index(dc.REGISTER_SHIFT_INDEX, "shifts", ["register_id"], unique=True,
                        postgresql_where=sa.text("status = 'open'"), sqlite_where=sa.text("status = 'open'"))
    op.create_index(dc.SHIFT_INDEX, "shifts", ["branch_id"], unique=True,
                    postgresql_where=sa.text("status = 'open' AND register_id IS NULL"),
                    sqlite_where=sa.text("status = 'open' AND register_id IS NULL"))

    for table in ("sales", "sale_returns", "customer_payments"):
        if "shift_id" not in _columns(bind, table):
            op.add_column(table, sa.Column("shift_id", sa.Integer, nullable=True))
            op.create_index(f"ix_{table}_shift_id", table, ["shift_id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = _tables(bind)

    for table in ("sales", "sale_returns", "customer_payments"):
        if table in tables and "shift_id" in _columns(bind, table):
            if f"ix_{table}_shift_id" in _indexes(bind, table):
                op.drop_index(f"ix_{table}_shift_id", table_name=table)
            with op.batch_alter_table(table) as batch:  # batch: SQLite can only drop a column by rebuilding
                batch.drop_column("shift_id")

    if "shifts" in tables:
        for name in (dc.SHIFT_INDEX, dc.REGISTER_SHIFT_INDEX):
            if name in _indexes(bind, "shifts"):
                op.drop_index(name, table_name="shifts")
        if "register_id" in _columns(bind, "shifts"):
            if "ix_shifts_register_id" in _indexes(bind, "shifts"):
                op.drop_index("ix_shifts_register_id", table_name="shifts")
            with op.batch_alter_table("shifts") as batch:
                batch.drop_column("register_id")
        # the branch-wide guard revision 0004 created
        op.create_index(dc.SHIFT_INDEX, "shifts", ["branch_id"], unique=True,
                        postgresql_where=sa.text("status = 'open'"), sqlite_where=sa.text("status = 'open'"))

    if "registers" in tables:
        op.drop_table("registers")
