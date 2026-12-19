"""#2230: a money row that lands in an accounting month is written through the closed-period guard.

The closed-period guard (`period_close.assert_expense_day_open`) freezes a month the owner has closed. It
is worth exactly what its call sites are worth: one writer that takes a date from the request and skips
the guard puts money into a frozen month, and nothing fails until the expense register and the ledger
disagree about that month. Reviewing that by hand does not survive the next writer, so the rule is
checked here, structurally:

    a function that builds a dated money row, or sets one of its dates, either
      (a) calls assert_expense_day_open itself,
      (b) is only reached from code that does, or
      (c) dates the row today - today can never be a closed month, because closing refuses the month it
          is in (409 `month_not_finished`, covered end to end by
          test_finance_error_i18n_rtl.py::test_month_not_finished_is_a_sentence), or
      (d) is named in KNOWN_UNGUARDED.

KNOWN_UNGUARDED is a debt ledger, not a ceiling. An entry that no longer describes the code fails the
suite, so it leaves together with the reason it existed.

Which rows are watched, and why only these: a row is watched when a human can choose the month it lands
in. `StockMovement`, `CustomerPayment` and `Sale` carry only `created_at`, so they are written today by
construction and stay out of scope; pulling them in would flag every transfer, every return and every
sale and the guard would be deleted as noise.
"""
import ast
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent / "app"

GUARD = "assert_expense_day_open"

# row model -> the columns that decide which accounting month the row lands in
MODEL_DATE_FIELDS = {
    "Expense": ("expense_date",),
    "SupplierPayment": ("paid_at",),
    "OpeningBalance": ("as_of",),
    "PurchaseOrder": ("order_date", "received_date", "approved_at"),
    "EmployeeAdvance": ("advance_date",),
    "PayrollPayment": ("paid_at",),
}
DATED_FIELDS = frozenset(field for fields in MODEL_DATE_FIELDS.values() for field in fields)

# a value that is the day the code runs, so the row cannot land in a month that is already closed.
# `local_now()` is app.models.base's stamp; `clock.today()`/`clock.now()` are app.core.clock's.
TODAY_CALLS = frozenset({"today", "now", "local_now"})
TODAY_NAMES = frozenset({"today", "now"})

# (module path, function) -> why this writer may skip the guard. One line, and it has to stay true.
KNOWN_UNGUARDED = {
    ("app/modules/platform/seed.py", "seed_database"):
        "#2230 the demo seed writes the dated history a demo starts from, and it runs only on an empty "
        "database (it answers skipped_existing_data as soon as a branch exists), so no month is closed yet",
}

# The writers this scan must see. They pin the scan itself: if a refactor moves a module or renames a
# function, this fails loudly instead of the scan quietly finding nothing and passing.
MUST_BE_WATCHED = {
    ("app/modules/finance/finance_service.py", "create_expense"),
    ("app/modules/finance/finance_service.py", "_update_expense_locked"),
    ("app/modules/finance/ledger_service.py", "set_opening_balances_flow"),
    ("app/modules/finance/opening_parties.py", "_write_version"),
    ("app/modules/hr/advance_service.py", "_create_advance_locked"),
    ("app/modules/hr/payroll_run.py", "run_payroll"),
    ("app/modules/purchasing/purchases_service.py", "create_purchase_order"),
    ("app/modules/purchasing/suppliers_service.py", "record_supplier_payment"),
    ("app/modules/pos/cash_out.py", "shift_cash_out"),
    ("app/modules/platform/seed.py", "seed_database"),
}


def _callee_name(node: ast.Call):
    """The name a call is written with, so `assert_expense_day_open(...)` and `period_close.assert_expense_day_open(...)`
    are the same call. Missing this made the first scan of this issue over-report four guarded functions."""
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_today(node) -> bool:
    """A date that is the day the code runs: `clock.today()`, `local_now()`, `date.today()`, or a local named
    `today`/`now`. Anything read off a payload, a request body or a stored row is not this."""
    if isinstance(node, ast.Call):
        return _callee_name(node) in TODAY_CALLS
    if isinstance(node, ast.Name):
        return node.id in TODAY_NAMES
    return False


class _Body(ast.NodeVisitor):
    """The nodes of one function body, without descending into nested functions or lambdas: a guard inside a
    helper the outer function never calls does not guard the outer function."""

    def __init__(self):
        self.calls = []
        self.date_sets = []

    def visit_FunctionDef(self, node):
        pass

    def visit_AsyncFunctionDef(self, node):
        pass

    def visit_Lambda(self, node):
        pass

    def visit_Call(self, node):
        self.calls.append(node)
        self.generic_visit(node)

    def visit_Assign(self, node):
        for target in node.targets:
            self._note_target(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self._note_target(node.target, node.value)
        self.generic_visit(node)

    def _note_target(self, target, value):
        # `exp.expense_date = payload.expense_date` is the back-dating shape this issue is about
        if isinstance(target, ast.Attribute) and target.attr in DATED_FIELDS:
            self.date_sets.append((target.attr, value, target.lineno))


class _Fn:
    """What the scan knows about one function."""

    def __init__(self, path: str, node, body: _Body):
        self.path = path
        self.name = node.name
        self.lineno = node.lineno
        self.key = (path, node.name)
        self.calls = body.calls
        self.date_sets = body.date_sets
        self.guarded = any(_callee_name(call) == GUARD for call in self.calls)
        self.built = sorted({name for name in (_callee_name(c) for c in self.calls) if name in MODEL_DATE_FIELDS})
        self.unsafe_dates = self._unsafe_dates()

    def _unsafe_dates(self):
        unsafe = []
        for call in self.calls:
            model = _callee_name(call)
            if model not in MODEL_DATE_FIELDS:
                continue
            for keyword in call.keywords:
                if keyword.arg in MODEL_DATE_FIELDS[model] and not _is_today(keyword.value):
                    unsafe.append((model, keyword.arg, keyword.value.lineno))
        for field, value, lineno in self.date_sets:
            if not _is_today(value):
                unsafe.append(("row", field, lineno))
        return unsafe

    @property
    def watched(self) -> bool:
        return bool(self.built or self.date_sets)

    def describe(self) -> str:
        rows = ", ".join(self.built) or "a dated row"
        return f"{self.path}:{self.lineno} {self.name} ({rows})"


def _parse(sources: dict) -> tuple:
    """{relative path: source} -> (functions, caller map). The caller map is how a helper that writes the row
    gets credit for the guard its callers run."""
    functions = []
    for path, source in sources.items():
        tree = ast.parse(source, filename=path)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                body = _Body()
                for statement in node.body:
                    body.visit(statement)
                functions.append(_Fn(path, node, body))

    by_key = {fn.key: fn for fn in functions}
    by_name = {}
    for fn in functions:
        by_name.setdefault(fn.name, []).append(fn)
    callers = {}
    for fn in functions:
        for call in fn.calls:
            targets = by_name.get(_callee_name(call)) or []
            if len(targets) == 1:  # an ambiguous name proves nothing about who reaches this function
                callers.setdefault(targets[0].key, set()).add(fn.key)
    return by_key, callers


def _reached_by_guard(fn: _Fn, by_key: dict, callers: dict, seen=frozenset()) -> bool:
    """True when every path into `fn` from a function nothing in app/ calls passes the guard. A function with no
    caller in app/ is an entry point, and an entry point has to run the guard itself."""
    if fn.guarded:
        return True
    if fn.key in seen:  # a cycle with no guard on it is not guarded
        return False
    upstream = callers.get(fn.key) or set()
    if not upstream:
        return False
    return all(_reached_by_guard(by_key[key], by_key, callers, seen | {fn.key}) for key in upstream)


def _unguarded_writers(by_key: dict, callers: dict) -> list:
    """Writers that skip the guard, do not date the row today, are not covered by a caller, and are not excused."""
    found = []
    for fn in by_key.values():
        if not fn.watched or fn.guarded or not fn.unsafe_dates:
            continue
        if fn.key in KNOWN_UNGUARDED:
            continue
        if _reached_by_guard(fn, by_key, callers):
            continue
        found.append(fn)
    return sorted(found, key=lambda fn: (fn.path, fn.lineno))


def _scan_app() -> tuple:
    sources = {}
    for path in sorted(APP_ROOT.rglob("*.py")):
        sources[path.relative_to(APP_ROOT.parent).as_posix()] = path.read_text(encoding="utf-8")
    return _parse(sources)


class ClosedPeriodGuard(unittest.TestCase):
    def test_every_dated_money_writer_goes_through_the_guard(self):
        by_key, callers = _scan_app()
        failures = _unguarded_writers(by_key, callers)
        self.assertEqual(
            [fn.describe() for fn in failures], [],
            "A writer of a dated money row skips the closed-period guard, so it can put money into a month the "
            "owner has closed. Call assert_expense_day_open(db, <the row's date>) before the write, or date the "
            "row with clock.today() if today is what it means, or name it in KNOWN_UNGUARDED with the reason and "
            "the issue it belongs to.",
        )

    def test_the_scan_sees_the_writers_it_is_meant_to_see(self):
        by_key, _ = _scan_app()
        missing = sorted(key for key in MUST_BE_WATCHED if key not in by_key or not by_key[key].watched)
        self.assertEqual(missing, [], "The scan no longer watches these writers, so it proves nothing about them")

    def test_the_exception_list_still_describes_the_code(self):
        by_key, callers = _scan_app()
        stale = []
        for key, reason in KNOWN_UNGUARDED.items():
            fn = by_key.get(key)
            if fn is None or not fn.watched:
                stale.append(f"{key}: no such writer any more, remove the entry ({reason})")
            elif fn.guarded or not fn.unsafe_dates or _reached_by_guard(fn, by_key, callers):
                stale.append(f"{key}: the guard now covers it, remove the entry ({reason})")
        self.assertEqual(stale, [], "KNOWN_UNGUARDED excuses code that changed underneath it")

    def test_the_scan_catches_a_writer_that_dates_the_row_from_the_request(self):
        sources = {"app/modules/x/rows.py": (
            "def record_expense(db, payload):\n"
            "    db.add(Expense(amount=payload.amount, expense_date=payload.expense_date))\n"
        )}
        by_key, callers = _parse(sources)
        self.assertEqual([fn.name for fn in _unguarded_writers(by_key, callers)], ["record_expense"])

    def test_the_scan_catches_a_writer_that_back_dates_an_existing_row(self):
        sources = {"app/modules/x/rows.py": (
            "def move_expense(exp, payload):\n"
            "    exp.expense_date = payload.expense_date\n"
        )}
        by_key, callers = _parse(sources)
        self.assertEqual([fn.name for fn in _unguarded_writers(by_key, callers)], ["move_expense"])

    def test_the_scan_accepts_the_three_ways_a_writer_is_covered(self):
        sources = {
            "app/modules/x/guarded.py": (
                "def record_expense(db, payload):\n"
                "    assert_expense_day_open(db, payload.expense_date)\n"
                "    db.add(Expense(expense_date=payload.expense_date))\n"
            ),
            "app/modules/x/today.py": (
                "def record_today(db):\n"
                "    db.add(Expense(expense_date=clock.today()))\n"
                "    db.add(SupplierPayment())\n"
            ),
            "app/modules/x/helper.py": (
                "def write_version(db, as_of):\n"
                "    db.add(OpeningBalance(as_of=as_of))\n"
                "def set_openings(db, payload):\n"
                "    assert_expense_day_open(db, payload.as_of)\n"
                "    write_version(db, payload.as_of)\n"
            ),
        }
        by_key, callers = _parse(sources)
        self.assertEqual([fn.describe() for fn in _unguarded_writers(by_key, callers)], [])

    def test_a_helper_reached_only_from_unguarded_code_is_flagged(self):
        sources = {"app/modules/x/helper.py": (
            "def write_version(db, as_of):\n"
            "    db.add(OpeningBalance(as_of=as_of))\n"
            "def set_openings(db, payload):\n"
            "    write_version(db, payload.as_of)\n"
        )}
        by_key, callers = _parse(sources)
        # the caller writes no row itself, so it is not watched; the helper it reaches is
        self.assertEqual([fn.name for fn in _unguarded_writers(by_key, callers)], ["write_version"])


if __name__ == "__main__":
    unittest.main()
