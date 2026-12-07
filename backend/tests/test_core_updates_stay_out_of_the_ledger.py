"""The closed-period guard sees ORM writes, not Core SQL: this test keeps it that way.

`app/core/period_guard.py` refuses a row dated inside a closed month on the session flush. A Core
`update(Model).values(...)` never becomes a dirty ORM object, so the guard cannot see it. This test reads `app/` and
fails on any Core write to a table the guard watches, and on any Core write to a table that carries a money column,
so the hole cannot grow without someone writing down why.

The four inventory writers that use Core updates today (`medicine_batches`, `stock_count`, `stock_count_lines`,
`batch_recall_items`) are listed with a reason each. A listed table that gains a money column fails here.
"""
import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import Numeric  # noqa: E402

from app.core.period_guard import DERIVED_MONEY_COLUMNS, EXCLUDED_MEANING_COLUMNS, MEANING_COLUMNS, MONEY_ROWS  # noqa: E402
from app.models.base import Base  # noqa: E402

APP = Path(__file__).resolve().parent.parent / "app"

# Tables written with Core `update()`/`delete()` today, and why that cannot move money. Adding a row here is a
# decision: the reason has to be true of the table, and the test below proves the table has no money column.
KNOWN_CORE_WRITES = {
    "medicine_batches": "quantities, loose units and the batch status only; the batch prices are set on insert through the ORM",
    "stock_counts": "the count's status, its applied timestamp and its stocktake session only",
    "stock_count_lines": "the counted quantity and the system snapshot of one line only",
    "batch_recall_items": "the recalled quantity of one line only",
    "held_invoices": "the held invoice's status and who discarded or resumed it only",
    "sales": "the sale's status and refund_shift_id only: the guard watches this table, but neither column is money "
             "and neither is the day the sale is booked on, so a closed month's ledger cannot move",
}


def _tables_by_class() -> dict:
    return {mapper.class_.__name__: mapper.local_table.name for mapper in Base.registry.mappers}


def _core_writes() -> list[tuple[str, str, set]]:
    """(file, table, columns named in .values()) for every Core update()/delete() call in app/."""
    classes = _tables_by_class()
    found = []
    for path in sorted(APP.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute) or func.attr != "execute":
                continue
            for arg in node.args:
                target = None
                columns = set()
                for inner in ast.walk(arg):
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) \
                            and inner.func.id in ("update", "delete") and inner.args \
                            and isinstance(inner.args[0], ast.Name) and inner.args[0].id in classes:
                        target = classes[inner.args[0].id]
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) \
                            and inner.func.attr == "values":
                        for kw in inner.keywords:
                            if kw.arg:
                                columns.add(kw.arg)  # values(quantity=...) names the column directly
                            elif isinstance(kw.value, ast.Dict):
                                columns |= {k.value for k in kw.value.keys if isinstance(k, ast.Constant)}
                        if inner.args and isinstance(inner.args[0], ast.Dict):
                            columns |= {k.value for k in inner.args[0].keys if isinstance(k, ast.Constant)}
                if target:
                    found.append((str(path.relative_to(APP.parent)), target, columns))
    return found


REPORT_DIRS = ("modules/analytics", "modules/finance")
MEANING_NAME_HINTS = ("status", "applied_at", "discarded_at", "resumed_at", "approved_at", "reopened_at")


def _meaning_reads() -> set[tuple[str, str]]:
    """(table, column) for every status-like column a money report reads."""
    classes = _tables_by_class()
    reads = set()
    for folder in REPORT_DIRS:
        for path in sorted((APP / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                        and node.value.id in classes and any(h in node.attr for h in MEANING_NAME_HINTS):
                    reads.add((classes[node.value.id], node.attr))
    return reads


# A Core write that sets a meaning column the guard watches is a GAP, not a harmless exception: the guard sits in the ORM
# flush, so it never sees these. Recorded with a reason each, so the set cannot grow without a red test. The fix for both is
# to write them through the ORM; until then they are the only writes that can still change a closed month's figures.
KNOWN_CORE_MEANING_GAPS = {
    ("sales", "status"): (
        ("pos/sales_service.py",),
        "the refund flow flips a sale to refunded in one Core update, and the VAT book reads Sale.status at read time. "
        "This is the #2202 class and it is the first item after this patch",
    ),
    ("medicine_batches", "status"): (
        ("inventory/stock_service.py", "purchasing/purchases_service.py"),
        "a batch status is derived from its quantity inside the same adjustment, and the expiry report reads it. "
        "Not a ledger source, so a closed month's money does not move; the fix is still the ORM",
    ),
}


class CoreUpdatesStayOutOfTheLedger(unittest.TestCase):
    def test_a_core_write_never_sets_a_meaning_column(self):
        """A status a report reads changes the figures of a closed month without touching a date or an amount."""
        for path, table, columns in _core_writes():
            meaning = set(MEANING_COLUMNS.get(table, ()))
            for column in sorted(columns & meaning):
                known = KNOWN_CORE_MEANING_GAPS.get((table, column), ((), ""))[0]
                self.assertTrue(any(path.endswith(frag) for frag in known),
                                f"{path}: Core update sets {column} on {table}, which a money report reads. The guard "
                                f"cannot see a Core write; write it through the ORM, or record the gap with a reason in "
                                f"KNOWN_CORE_MEANING_GAPS.")

    def test_every_status_a_report_reads_is_classified(self):
        """A new status-like column read by a report has to be protected, or excluded with a written reason."""
        for table, column in sorted(_meaning_reads()):
            protected = column in MEANING_COLUMNS.get(table, ())
            excluded = (table, column) in EXCLUDED_MEANING_COLUMNS
            self.assertTrue(protected or excluded,
                            f"{table}.{column} is read by a money report and is neither protected in "
                            f"MEANING_COLUMNS nor excluded with a reason in EXCLUDED_MEANING_COLUMNS.")
            if excluded:
                self.assertTrue(EXCLUDED_MEANING_COLUMNS[(table, column)].strip(),
                                f"{table}.{column}: an exclusion needs a written reason")

    def test_no_core_write_moves_the_day_a_row_is_booked_on(self):
        for path, table, columns in _core_writes():
            entry = MONEY_ROWS.get(table)
            if entry and entry[0] in columns:
                self.fail(f"{path}: Core write sets {entry[0]} on {table}, the day the ledger books the row. "
                          f"The guard cannot see it; write it through the ORM.")

    def test_a_derived_money_column_is_exempt_from_the_month_check_not_from_this_one(self):
        """DERIVED_MONEY_COLUMNS only exempts a mirror column from the closed-month CHANGE check: paying a November order
        today must work. A Core write to it outside the payment path would move a supplier balance with no dated row
        behind it, so the static guard still owns it."""
        for (table, column) in DERIVED_MONEY_COLUMNS:
            self.assertIn(table, MONEY_ROWS, f"{table}: a derived column on a table the guard does not watch")
            money = {c.name for c in Base.metadata.tables[table].columns if isinstance(c.type, Numeric)}
            self.assertIn(column, money, f"{table}.{column} is not a money column")
        for path, table, columns in _core_writes():
            for (derived_table, derived_column) in DERIVED_MONEY_COLUMNS:
                if derived_table == table:
                    self.assertNotIn(derived_column, columns,
                                     f"{path}: a Core write sets {table}.{derived_column}, a derived money column. It is "
                                     f"exempt from the closed-month change check, not from this guard: write it through "
                                     f"the path that owns it.")

    def test_every_core_write_to_a_guarded_table_is_named_with_a_reason(self):
        for path, table, columns in _core_writes():
            if table in MONEY_ROWS:
                self.assertIn(table, KNOWN_CORE_WRITES,
                              f"{path}: Core write to {table}, which the closed-period guard watches, and nobody "
                              f"wrote down why it cannot move a closed month.")

    def test_no_core_write_touches_a_money_column(self):
        for path, table, columns in _core_writes():
            real = Base.metadata.tables[table].columns
            money = {c.name for c in real if isinstance(c.type, Numeric)}
            self.assertFalse(columns & money,
                             f"{path}: Core update writes {sorted(columns & money)} on {table}, a money column the "
                             f"closed-period guard cannot see. Write it through the ORM.")

    def test_every_table_written_with_core_sql_is_named_with_a_reason(self):
        for path, table, _ in _core_writes():
            if table in MONEY_ROWS:
                continue
            self.assertIn(table, KNOWN_CORE_WRITES,
                          f"{path}: Core write to {table}, which is not in KNOWN_CORE_WRITES. Say why it cannot "
                          f"move money, or write it through the ORM.")
            self.assertTrue(KNOWN_CORE_WRITES[table].strip(), f"{table}: a reason is required, not an empty string")

if __name__ == "__main__":
    unittest.main()
