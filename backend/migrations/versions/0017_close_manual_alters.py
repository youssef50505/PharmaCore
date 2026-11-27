"""Close the manual start-up ALTERs: every column, index and data fold app.main used to apply by hand.

Revision ID: 0017_close_manual_alters
Revises: 0016_catalog_import
Create Date: 2026-11-27

Until now app/main.py added missing columns and indexes at every start (_apply_safe_sqlite_migrations),
created the bonus unique index (_ensure_bonus_unique_index) and folded retired roles (_merge_old_roles).
This revision does all of it once, so main.py can stop changing the schema.

Everything is idempotent: a column, index or role that is already right is left alone, so it is safe on a
database made by the current models (nothing to do), on an old database that was stamped at the baseline,
and when run twice. Nothing is deleted. The type of each column is the type the models use today
(money columns are NUMERIC, as 0011/0012 made them), not the FLOAT the old ALTERs wrote.

Rollback: `alembic downgrade 0016_catalog_import` does nothing to the schema (the columns stay: the
application needs them and dropping them would lose data). The role fold is reversed with the SQL in
docs/migrations.md.
"""
import re

from alembic import op
import sqlalchemy as sa

revision = "0017_close_manual_alters"
down_revision = "0016_catalog_import"
branch_labels = None
depends_on = None

_S = sa.String
# (table, column, type, nullable, server_default) -- frozen copy of the models at this revision.
COLUMNS = [
    ("medicine_batches", "selling_price", sa.Numeric(14, 4), True, None),
    ("medicine_batches", "purchase_order_id", sa.Integer(), True, None),
    ("medicine_batches", "loose_units", sa.Integer(), False, "0"),
    ("sales", "idempotency_key", _S(120), True, None),
    ("sales", "wallet_fee", sa.Numeric(14, 2), True, "0"),
    ("sales", "customer_name", _S(140), True, ""),
    ("sales", "customer_phone", _S(40), True, ""),
    ("sales", "customer_address", _S(255), True, ""),
    ("sales", "order_type", _S(20), True, "pickup"),
    ("sales", "driver_id", sa.Integer(), True, None),
    ("sales", "driver_name", _S(140), True, ""),
    ("sales", "session_id", sa.Integer(), True, None),
    ("sales", "eta_uuid", _S(80), True, ""),
    ("sales", "eta_status", _S(20), True, "pending_config"),
    ("shifts", "difference_reason", _S(255), True, ""),
    ("shifts", "reopened_by", sa.Integer(), True, None),
    ("shifts", "reopened_at", sa.DateTime(), True, None),
    ("shifts", "reopen_reason", _S(255), True, ""),
    ("shifts", "opened_session_id", sa.Integer(), True, None),
    ("shifts", "closed_session_id", sa.Integer(), True, None),
    ("expenses", "session_id", sa.Integer(), True, None),
    ("supplier_payments", "session_id", sa.Integer(), True, None),
    ("supplier_payments", "branch_id", sa.Integer(), True, None),
    ("stock_movements", "session_id", sa.Integer(), True, None),
    ("audit_logs", "session_id", sa.Integer(), True, None),
    ("audit_logs", "branch_id", sa.Integer(), True, None),
    ("attendance", "source", _S(12), True, "manual"),
    ("attendance", "session_id", sa.Integer(), True, None),
    ("sale_items", "unit", _S(10), True, "box"),
    ("leaves", "hours", sa.Float(), True, None),
    ("medicines", "strips_per_box", sa.Integer(), True, "1"),
    ("medicines", "tablets_per_strip", sa.Integer(), True, "1"),
    ("medicines", "egs_tax_code", _S(60), True, ""),
    ("medicines", "gtin", _S(14), True, None),
    ("medicines", "official_price", sa.Numeric(14, 4), True, None),
    ("medicines", "official_price_updated_at", sa.DateTime(), True, None),
    ("users", "perm_allow", sa.Text(), True, "[]"),
    ("users", "perm_deny", sa.Text(), True, "[]"),
    ("users", "weekly_off", _S(120), True, "Friday"),
    ("users", "token_version", sa.Integer(), False, "0"),
    ("users", "overtime_limit_hours", sa.Float(), True, None),
    ("users", "overtime_multiplier", sa.Float(), True, None),
    ("users", "pin_hash", _S(255), True, ""),
    ("users", "pin_set_at", sa.DateTime(), True, None),
    ("users", "hire_date", sa.Date(), True, None),
    ("users", "termination_date", sa.Date(), True, None),
    ("users", "contract_type", _S(30), True, ""),
    ("users", "contract_end_date", sa.Date(), True, None),
    ("users", "contract_notes", _S(500), True, ""),
    ("users", "previous_role", _S(30), True, None),
]

# (index name, table, columns)
INDEXES = [
    ("ix_sales_cashier_id", "sales", ["cashier_id"]),
    ("ix_sales_status", "sales", ["status"]),
    ("ix_sales_branch_status_created", "sales", ["branch_id", "status", "created_at"]),
    ("ix_sales_eta_uuid", "sales", ["eta_uuid"]),
    ("ix_sale_items_sale_id", "sale_items", ["sale_id"]),
    ("ix_attendance_user_date", "attendance", ["user_id", "work_date"]),
    ("ix_audit_logs_action", "audit_logs", ["action"]),
    ("ix_expenses_branch_id", "expenses", ["branch_id"]),
    ("ix_leaves_user_id", "leaves", ["user_id"]),
    ("ix_po_items_po_id", "purchase_order_items", ["purchase_order_id"]),
    ("ix_batches_branch_status_expiry", "medicine_batches", ["branch_id", "status", "expiry_date"]),
    ("ix_medicines_ingredient_strength", "medicines", ["active_ingredient", "strength"]),
]

# Retired role -> replacement (frozen copy of MERGED_ROLES). The old role is kept in users.previous_role.
MERGED_ROLES = {"cashier": "assistant", "shift_manager": "pharmacist", "inventory_manager": "pharmacist"}


def _index_names(insp, table):
    return {i["name"] for i in insp.get_indexes(table)}


def _add_missing_columns(bind) -> set:
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    added = set()
    for table, name, type_, nullable, default in COLUMNS:
        if table not in tables:
            continue
        if name in {c["name"] for c in insp.get_columns(table)}:
            continue
        server_default = None if default is None else sa.text("'" + default.replace("'", "''") + "'") if isinstance(type_, (sa.String, sa.Text)) else sa.text(default)
        op.add_column(table, sa.Column(name, type_, nullable=nullable, server_default=server_default))
        added.add((table, name))
    return added


def _create_missing_indexes(bind) -> None:
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())
    for name, table, cols in INDEXES:
        if table in tables and name not in _index_names(insp, table):
            op.create_index(name, table, cols)
    # Unique indexes: never created over existing duplicates (that would fail half way); log-free skip,
    # the application's own checks keep refusing duplicates and docs/migrations.md says how to find them.
    if "sales" in tables and "ix_sales_idempotency_key" not in _index_names(insp, "sales"):
        dup = bind.execute(sa.text("SELECT COUNT(*) FROM (SELECT 1 FROM sales WHERE idempotency_key IS NOT NULL "
                                   "GROUP BY idempotency_key HAVING COUNT(*) > 1) d")).scalar()
        if not dup:
            op.create_index("ix_sales_idempotency_key", "sales", ["idempotency_key"], unique=True)
    if "medicines" in tables and "gtin" in {c["name"] for c in insp.get_columns("medicines")} \
            and "uq_medicines_gtin" not in _index_names(insp, "medicines"):
        dup = bind.execute(sa.text("SELECT COUNT(*) FROM (SELECT 1 FROM medicines WHERE gtin IS NOT NULL "
                                   "GROUP BY gtin HAVING COUNT(*) > 1) d")).scalar()
        if not dup:
            op.create_index("uq_medicines_gtin", "medicines", ["gtin"], unique=True)
    if "payroll_bonuses" in tables and "uq_payroll_bonus_user_month" not in _index_names(insp, "payroll_bonuses"):
        op.create_index("uq_payroll_bonus_user_month", "payroll_bonuses", ["user_id", "month"], unique=True)


def _refuse_duplicate_bonuses(bind) -> None:
    """Checked before anything changes, so a refusal leaves the database exactly as it was (SQLite DDL is not transactional)."""
    insp = sa.inspect(bind)
    if "payroll_bonuses" not in insp.get_table_names() or "uq_payroll_bonus_user_month" in _index_names(insp, "payroll_bonuses"):
        return
    dup = bind.execute(sa.text("SELECT COUNT(*) FROM (SELECT 1 FROM payroll_bonuses GROUP BY user_id, month "
                               "HAVING COUNT(*) > 1) d")).scalar()
    if dup:
        raise RuntimeError(f"payroll_bonuses has {dup} duplicate (user, month) group(s): fix them, then run the upgrade again "
                           "(see docs/migrations.md). Nothing was changed by this revision.")


def _backfill_units(bind) -> None:
    """First time only: read "24 Capsules" style package sizes as tablets per box. Strips stay 1 until a pharmacist sets them."""
    rows = bind.execute(sa.text("SELECT id, package_size FROM medicines")).fetchall()
    for rid, size in rows:
        mt = re.match(r"\s*(\d+)\s*(tab|cap|lozen|sach)", size or "", re.I)
        if mt and int(mt.group(1)) > 1:
            bind.execute(sa.text("UPDATE medicines SET tablets_per_strip = :n, strips_per_box = 1 WHERE id = :i"),
                         {"n": int(mt.group(1)), "i": rid})


def _merge_old_roles(bind) -> None:
    insp = sa.inspect(bind)
    if "users" not in insp.get_table_names():
        return
    for old, new in MERGED_ROLES.items():
        bind.execute(sa.text("UPDATE users SET previous_role = role, role = :new WHERE role = :old"), {"new": new, "old": old})


def upgrade() -> None:
    bind = op.get_bind()
    _refuse_duplicate_bonuses(bind)
    added = _add_missing_columns(bind)
    _create_missing_indexes(bind)
    if ("medicines", "tablets_per_strip") in added:
        _backfill_units(bind)
    _merge_old_roles(bind)


def downgrade() -> None:
    # Columns and indexes stay on purpose: the application needs them and dropping them loses data.
    pass
