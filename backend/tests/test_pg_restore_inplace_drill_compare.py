"""The in-place restore drill's comparison must be able to fail, and must not fail on the one table the restore
itself writes.

The drill is a CI job (db-resilience.yml, postgres-restore-inplace) and its --tamper run is what proves a green run
means something. These tests pin the comparison itself, without a database: a changed sale has to be reported, a
restore's own audit line must not be.
"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from scripts.pg_restore_inplace_drill import compare  # noqa: E402


def books(**overrides):
    base = {
        "rows": {"sales": 4, "sale_items": 8, "audit_logs": 17, "medicines": 1},
        "sales_count": 4,
        "sales_total": "105.00",
        "purchases_total": "500.00",
        "supplier_payments_total": "400.00",
        "suppliers_owed": "1100.00",
        "customers_owe": "265.00",
        "ledger": {"1000": "4760.00", "1200": "20430.00"},
        "ledger_balanced": True,
        "balance_sheet": {"assets": "25085.00", "liabilities": "1600.00", "balanced": True},
        "reconciliation": {"payables": "0.00", "receivables": "0.00", "insurance": "0.00"},
    }
    base.update(overrides)
    return base


def test_an_identical_restore_reports_nothing():
    assert compare(books(), books()) == []


def test_the_restores_own_audit_line_is_not_a_difference():
    after = books(rows={**books()["rows"], "audit_logs": 19})
    assert compare(books(), after) == []


def test_a_lost_audit_row_is_a_difference():
    after = books(rows={**books()["rows"], "audit_logs": 15})
    problems = compare(books(), after)
    assert any("audit" in p for p in problems), problems


def test_a_changed_sale_is_caught_in_the_money_figures():
    after = books(sales_total="106.00", ledger={"1000": "4761.00", "1200": "20430.00"})
    problems = compare(books(), after)
    assert any(p.startswith("sales_total") for p in problems), problems
    assert any(p.startswith("ledger") for p in problems), problems


def test_a_missing_sale_row_is_caught():
    after = books(rows={**books()["rows"], "sales": 3}, sales_count=3)
    problems = compare(books(), after)
    assert any(p.startswith("rows[sales]") for p in problems), problems
    assert any(p.startswith("sales_count") for p in problems), problems


def test_an_unbalanced_ledger_on_the_restored_copy_is_caught():
    problems = compare(books(), books(ledger_balanced=False))
    assert any("not balanced" in p for p in problems), problems
