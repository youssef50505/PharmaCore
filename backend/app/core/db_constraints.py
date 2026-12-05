"""Database-level guards that back up the application checks (advisory locks and WRITE_LOCK stay the first line).

1. shifts: at most one open shift per register, and (for rows written without a register) at most one open
   shift per branch (partial unique indexes; PostgreSQL and SQLite).
2. rota_entries (PostgreSQL 14+ only): no two slots of one employee overlap, with the week wrapping around
   (Sunday night into Monday) exactly like the application's overlap check. SQLite keeps the application check.

Used by the models (fresh installs through create_all) and by the Alembic revision (existing installs).
"""
import re

SHIFT_INDEX = "uq_shifts_one_open_per_branch"
REGISTER_SHIFT_INDEX = "uq_shifts_one_open_per_register"
ROTA_CONSTRAINT = "ex_rota_no_overlap_per_user"

WEEK = 10080  # minutes in a week
USER_STRIDE = 20000  # each employee gets their own band of the number line, so slots of different users never overlap


def _m(col: str) -> str:
    return f"(substr({col}, 1, 2)::int * 60 + substr({col}, 4, 2)::int)"


# Week-minute interval of a slot, offset into the employee's band. A slot that runs past the end of the week
# is split in two pieces (end of week, start of week). An end time that is not after the start means "past midnight".
_DUR = f"(CASE WHEN {_m('end_time')} - {_m('start_time')} <= 0 THEN {_m('end_time')} - {_m('start_time')} + 1440 ELSE {_m('end_time')} - {_m('start_time')} END)"
_START = f"(weekday * 1440 + {_m('start_time')})"
_BASE = f"(user_id::bigint * {USER_STRIDE})"
ROTA_RANGE_SQL = (
    f"(CASE WHEN {_START} + {_DUR} <= {WEEK} "
    f"THEN int8multirange(int8range({_BASE} + {_START}, {_BASE} + {_START} + {_DUR})) "
    f"ELSE int8multirange(int8range({_BASE} + {_START}, {_BASE} + {WEEK}), int8range({_BASE}, {_BASE} + {_START} + {_DUR} - {WEEK})) END)"
)
ROTA_ADD_SQL = f"ALTER TABLE rota_entries ADD CONSTRAINT {ROTA_CONSTRAINT} EXCLUDE USING gist ({ROTA_RANGE_SQL} WITH &&)"
ROTA_DROP_SQL = f"ALTER TABLE rota_entries DROP CONSTRAINT IF EXISTS {ROTA_CONSTRAINT}"


def _aliased(alias: str) -> str:
    return re.sub(r"\b(user_id|weekday|start_time|end_time)\b", rf"{alias}.\1", ROTA_RANGE_SQL)


def rota_overlap_pairs_sql() -> str:
    return (
        "SELECT a.id AS a_id, b.id AS b_id, a.user_id FROM rota_entries a JOIN rota_entries b "
        f"ON a.user_id = b.user_id AND a.id < b.id WHERE {_aliased('a')} && {_aliased('b')} ORDER BY a.user_id, a.id LIMIT 50"
    )


def pg_supports_rota_constraint(connection) -> bool:
    return connection.dialect.name == "postgresql" and connection.exec_driver_sql("SHOW server_version_num").scalar() is not None \
        and int(connection.exec_driver_sql("SHOW server_version_num").scalar()) >= 140000


# 3. Value guards (CHECK constraints) for money and counts that the integrity scan already treats as errors
#    when wrong. table -> [(constraint name, SQL condition)]. A NULL value passes a CHECK, so optional columns stay optional.
#    Fresh installs get them through the models (create_all); existing PostgreSQL installs through revision 0023
#    (which refuses, listing rows, when old data breaks one). Existing SQLite files cannot take a CHECK without a
#    table rebuild, so revision 0030 adds BEFORE INSERT/UPDATE triggers with the same rules (also refusing, listing rows).
VALUE_CHECKS = {
    "users": [("ck_users_salary_non_negative", "salary >= 0")],
    "customers": [("ck_customers_debt_non_negative", "debt_balance >= 0")],
    "expenses": [("ck_expenses_amount_positive", "amount > 0")],
    "payroll_bonuses": [("ck_payroll_bonuses_amount_non_negative", "amount >= 0")],
    "employee_advances": [("ck_employee_advances_amount_positive", "amount > 0")],
    "shifts": [("ck_shifts_opening_cash_non_negative", "opening_cash >= 0")],
    "statutory_settlements": [
        ("ck_statutory_settlements_amount_positive", "amount > 0"),
        ("ck_statutory_settlements_parts_non_negative",
         "insurance_amount >= 0 AND tax_amount >= 0 AND employer_amount >= 0"),
    ],
}


# 4. Stock guards (revision 0060). Kept apart from VALUE_CHECKS so the older revisions 0023 and 0030 keep doing exactly what
#    they did. quantity was only a model CHECK (fresh installs); loose_units had no guard at all. Existing installs get both
#    through revision 0060 (PostgreSQL CHECK, SQLite triggers), which refuses with a listing when old rows break one.
STOCK_CHECKS = {
    "medicine_batches": [
        ("ck_batch_quantity_non_negative", "quantity >= 0"),
        ("ck_batch_loose_units_non_negative", "loose_units >= 0"),
    ],
}


def value_checks(table: str) -> list:
    """The CheckConstraint objects for one table, for the model's __table_args__."""
    from sqlalchemy import CheckConstraint
    rules = VALUE_CHECKS.get(table, []) + STOCK_CHECKS.get(table, [])
    return [CheckConstraint(cond, name=name) for name, cond in rules]
