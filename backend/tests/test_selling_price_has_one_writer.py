"""The selling-price guard is on the field, not on the form.

One exception is marked at its line with `# noqa: selling_price`: the batch's own selling price
(`MedicineBatch.selling_price`, importing/executor.py). The guard asks about the medicine's default shelf price - the
one the form edits and the invoice reads. A batch price is a different thing, and whether it reaches what the
customer pays has NOT been measured. The batch price reaches the customer when the shop runs `pricing_policy=batch_price`
(the default is `default_price`); that is issue #2347. If it does reach the invoice, the guard has to cover it too.
This exception comes back when that setting is switched on for a shop, or when `pricing_policy` leaves the settings
screen. Widening this guard without that answer would change how the import prices stock at night, unmeasured.

The exception is COUNTED, not just read: at most one marked line may exist in the tree, and the marker has to name the
issue that removes it. `# noqa` is the easiest thing in the world to copy, and a test that allows an uncounted
exception is an exception that is three by next month. The count is a CEILING, not an equality: a test that insists on
exactly one marker turns red when the debt is paid, and the next person weakens the test instead of closing the issue.
Measured on `ba59d3f5`: removing the marked write gave `0 != 1` - the test fought the repair.

A guard that lives inside one service is walked around by the next writer of the same column - the import executor
and the purchase receipt both wrote `Medicine.selling_price` without ever calling it, and nothing failed. This test
is the shape check that makes a second writer impossible to add quietly: it reads the source of every module and
fails, naming the file and the expression, when something assigns the price outside the one entry point.

The three writers this used to name by line (`medicines_service`'s create path, and the receipt's two price columns)
are fixed and the assertion is GREEN on main since #2332. It is not a count and not a "no new offenders" tolerance: it
asserts the tree has no writer the guard does not see, and anything it prints is remaining work, not an allowance. If
it goes red, the lines it prints are what to fix; the baseline does not move. Lines move, so offenders are reported as
file + expression, never as a line number the reader is expected to trust a week later.

A variable key is the same hole in a different shape. `setattr(med, key, value)` over a payload's fields writes the
price whenever the payload carries that key, and a scanner that only reads `setattr(x, "selling_price", ...)` sees
nothing. Measured on main: the update path skips the price key before that loop (`if key == "selling_price": continue`)
because the guard already moved the price - so the write is safe today, and the scanner could not have told you. This
file now requires that skip: inside a function that handles the field, a variable-key `setattr` is an offender unless
something before it in the same loop refuses that key (`continue`, `raise` or `return`).

The boundary of that check, stated so it is not mistaken for more: a function that never mentions the field is not
flagged, because a variable key there is generic plumbing (audit, attribution, branch scoping) and demanding a price
skip in all of it would be noise that gets the test deleted. So this catches the price-handling paths - the ones that
can actually carry the key - not every `setattr` in the codebase.
"""
import ast
import os
import re
import sys
import unittest
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

APP = _BACKEND / "app"

# The only places allowed to write the price: the column definition, and the one entry point that decides whether a
# move may happen. Anything else is a second way in, whatever its intentions.
ALLOWED = {
    "app/models/catalog_inventory.py",          # the column itself
    "app/modules/catalog/price_change_guard.py",  # the entry point every writer has to go through
}

FIELD = "selling_price"


MARKER = "noqa: selling_price"


def _enclosing_function(tree: ast.AST, line: int):
    """The innermost function around `line`, or None."""
    best = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.lineno <= line <= (node.end_lineno or node.lineno):
            if best is None or node.lineno > best.lineno:
                best = node
    return best


def _mentions_field(node: ast.AST) -> bool:
    return any(isinstance(c, ast.Constant) and c.value == FIELD for c in ast.walk(node))


def _enclosing_loop(tree: ast.AST, line: int):
    """The innermost for/while around `line`, or None."""
    best = None
    for node in ast.walk(tree):
        if not isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            continue
        if node.lineno <= line <= (node.end_lineno or node.lineno):
            if best is None or node.lineno > best.lineno:
                best = node
    return best


def _refuses_the_field_before(loop: ast.AST, line: int, field: str) -> bool:
    """Does this loop refuse `field` before `line`?

    `if key == "selling_price": continue` is the shape; a `raise` or a `return` under the same condition refuses it
    just as well, and the import executor uses the raise form. Checked by line order inside the same loop, not by
    reachability: a refusal placed after the setattr does not protect it, and one in a different loop does not either.
    """
    for node in ast.walk(loop):
        if not isinstance(node, ast.If) or node.lineno >= line:
            continue
        if not _mentions_field(node.test):
            continue
        if any(isinstance(s, (ast.Continue, ast.Raise, ast.Return)) for s in ast.walk(node)):
            return True
    return False


def writes_in(tree: ast.AST, source: str) -> list[tuple[int, str]]:
    """Every expression that can assign the field, with the reason it was flagged.

    Shapes: `x.selling_price = ...`, `+=`, `setattr(x, 'selling_price', ...)`, `setattr(x, <variable>, ...)` inside a
    function that handles the field, and `query.update().values(selling_price=...)`.
    """
    found: list[tuple[int, str]] = []
    marked = {i + 1 for i, text in enumerate(source.splitlines()) if MARKER in text}
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        for t in targets:
            if isinstance(t, ast.Attribute) and t.attr == FIELD:
                found.append((node.lineno, f"{FIELD} = ..."))
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name == "setattr" and len(node.args) >= 2:
            key = node.args[1]
            if isinstance(key, ast.Constant):
                if key.value == FIELD:
                    found.append((node.lineno, "setattr with the field named"))
                continue
            function = _enclosing_function(tree, node.lineno)
            if function is None or not _mentions_field(function):
                continue  # generic plumbing: this function cannot carry the price key
            loop = _enclosing_loop(tree, node.lineno)
            if loop is None:
                found.append((node.lineno, f"setattr(..., {ast.unparse(key)}, ...) with the field in scope and no "
                                           f"loop refusing it"))
            elif not _refuses_the_field_before(loop, node.lineno, FIELD):
                found.append((node.lineno, f"setattr(..., {ast.unparse(key)}, ...) with nothing refusing "
                                           f"{FIELD} before it in the loop"))
        if name == "values" and any(k.arg == FIELD for k in node.keywords):
            found.append((node.lineno, f"values({FIELD}=...)"))
    deduped = {line: reason for line, reason in found if line not in marked}
    return sorted(deduped.items())


class OneWriterTests(unittest.TestCase):
    def test_the_marked_exception_can_be_paid_off_but_not_added_to(self):
        """Zero markers is the goal. The marker may shrink, never grow, never sit there unnamed."""
        marked = []
        for path in sorted(APP.rglob("*.py")):
            for i, text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if MARKER in text:
                    marked.append((f"{path.relative_to(_BACKEND).as_posix()}:{i}", text))
        self.assertLessEqual(len(marked), 1,
                             "one marked exception is allowed at a time, no more: "
                             + ", ".join(where for where, _ in marked))
        for where, text in marked:
            self.assertTrue(where.startswith("app/modules/catalog/importing/executor.py:"),
                            f"{where}: the marked exception is the import's batch price, not something else")
            self.assertRegex(text, r"#\d+",
                             f"{where}: a marker with no issue number is a permanent exception; name the issue that "
                             f"removes it")

    def test_nothing_writes_the_selling_price_outside_the_entry_point(self):
        offenders = []
        for path in sorted(APP.rglob("*.py")):
            rel = path.relative_to(_BACKEND).as_posix()
            if rel in ALLOWED:
                continue
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            for line, reason in writes_in(tree, source):
                offenders.append(f"{rel}:{line} ({reason})")
        self.assertEqual(offenders, [], "the selling price is written outside the entry point: " + ", ".join(offenders))


if __name__ == "__main__":
    unittest.main()


class BatchPriceConstructorTests(unittest.TestCase):
    """A lot is built with a price copied from somewhere, or with one the guard already approved - never with a
    number invented at the call site (#2385: a lot added at 400.00 on a 68.00 medicine was charged by the till under
    `pricing_policy=batch_price`, with no history row and no limit).

    Copies are not price moves: transit, branch transfer and a return to stock all carry `batch.selling_price` from
    the row they came from, and they must not be sent through the guard - that would block stock movement to protect
    a price nobody changed.

    Nothing is exempt today: the purchase receipt's own batch price (`purchases_service.py`,
    `MedicineBatch(selling_price=batch_sell)`) was the one counted exception, and it now enters through
    `price_change_guard.apply_to_batch` (#2385). The set stays here, empty, so the next exception has to be
    named, counted and given the condition that removes it - a permanent exception for an unguarded write is
    the guard eating its own tail.
    """
    # Empty since #2385 area 3: `receive_purchase_order` sends the lot's price through `apply_to_batch` instead of
    # building the lot with a number handed to it. Keyed by file and enclosing function, not by line: a line number
    # moves the moment anyone edits the file.
    KNOWN_UNGUARDED = {}

    def test_the_remedy_this_exception_waits_for_exists(self):
        """The exception names the call that removes it, so that call has to exist.

        Without this, renaming `apply_to_batch` turns a temporary exception into a permanent one: the entry
        would still match its call site, still be counted, and nobody would notice the remedy had gone.
        """
        source = (APP / "modules/catalog/price_change_guard.py").read_text(encoding="utf-8")
        functions = {node.name for node in ast.walk(ast.parse(source))
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertIn("apply_to_batch", functions,
                      "the exception in KNOWN_UNGUARDED waits for price_change_guard.apply_to_batch; it is gone")
        for (rel, function), reason in self.KNOWN_UNGUARDED.items():
            self.assertTrue((_BACKEND / rel).exists(), f"{rel} is allowlisted but no such file exists")
            self.assertIn(function, (_BACKEND / rel).read_text(encoding="utf-8"),
                          f"{rel} no longer defines {function}; the exception points at nothing")
            self.assertRegex(reason, r"#\d+",
                             f"{function}: the exception has to name the issue that removes it")
            # Exactly one, so an entry cannot hedge across two issues and leave a reader to guess which
            # one closes it: two issue numbers on one entry means following the closed one reads as
            # "fixed" while the exception is still needed.
            self.assertEqual(len(re.findall(r"#\d+", reason)), 1,
                             f"{function}: name the one issue that closes this, not a neighbour too")

    def test_a_lot_is_never_built_with_a_price_from_thin_air(self):
        offenders = []
        seen_known = set()
        for path in sorted(APP.rglob("*.py")):
            rel = path.relative_to(_BACKEND).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            funcs = [(f.lineno, f.end_lineno or f.lineno, f.name) for f in ast.walk(tree)
                     if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if getattr(node.func, "id", None) != "MedicineBatch":
                    continue
                for kw in node.keywords:
                    if kw.arg != "selling_price":
                        continue
                    value = kw.value
                    copied = (isinstance(value, ast.Attribute) and value.attr == "selling_price") or \
                             isinstance(value, ast.Subscript)
                    if copied:
                        continue
                    owner = next((name for start, end, name in funcs if start <= node.lineno <= end), "")
                    key = (rel, owner)
                    if key in self.KNOWN_UNGUARDED:
                        seen_known.add(key)
                        continue
                    offenders.append(f"{rel}:{node.lineno} ({ast.unparse(value)})")
        self.assertEqual([], offenders,
                         "a batch price entered outside the guard: " + ", ".join(offenders))
        self.assertEqual(set(self.KNOWN_UNGUARDED), seen_known,
                         "the counted exception moved or disappeared; re-check it: "
                         + ", ".join(f"{f}:{fn}" for f, fn in sorted(seen_known)))
