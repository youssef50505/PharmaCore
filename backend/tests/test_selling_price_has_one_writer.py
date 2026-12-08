"""The selling-price guard is on the field, not on the form.

One exception is marked at its line with `# noqa: selling_price`: the batch's own selling price
(`MedicineBatch.selling_price`, importing/executor.py). The guard asks about the medicine's default shelf price - the
one the form edits and the invoice reads. A batch price is a different thing, and whether it reaches what the
customer pays has NOT been measured. The batch price reaches the customer when the shop runs `pricing_policy=batch_price`
(the default is `default_price`); that is issue #2347. If it does reach the invoice, the guard has to cover it too.
This exception comes back when that setting is switched on for a shop, or when `pricing_policy` leaves the settings
screen. Widening this guard without that answer would change how the import prices stock at night, unmeasured.

The exception is COUNTED, not just read: exactly one marked line may exist in the tree. `# noqa` is the easiest thing
in the world to copy, and a test that allows an uncounted exception is an exception that is three by next month.

A guard that lives inside one service is walked around by the next writer of the same column - the import executor
and the purchase receipt both wrote `Medicine.selling_price` without ever calling it, and nothing failed. This test
is the shape check that makes a second writer impossible to add quietly: it reads the source of every module and
fails, naming the file and the line, when something assigns the price outside the one entry point.

This assertion is RED on this branch until #2332 lands, and it is meant to be: it names exactly three lines that are
area 2's work (medicines_service.py:577, purchases_service.py:697 and :705). The import was the fourth and fifth. Do
not weaken it to "no new offenders" or to a count: the point is that the tree has no writer the guard does not see,
and the list it prints is the remaining work, not a tolerance.
"""
import ast
import os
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


def writes_in(tree: ast.AST, source: str) -> list[int]:
    """Every line that assigns the field: `x.selling_price = ...`, `+=`, `setattr(x, 'selling_price', ...)` and
    `query.update().values(selling_price=...)`."""
    lines: list[int] = []
    marked = {i + 1 for i, text in enumerate(source.splitlines()) if MARKER in text}
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]
        for t in targets:
            if isinstance(t, ast.Attribute) and t.attr == FIELD:
                lines.append(node.lineno)
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
            if name == "setattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                    and node.args[1].value == FIELD:
                lines.append(node.lineno)
            if name == "values" and any(k.arg == FIELD for k in node.keywords):
                lines.append(node.lineno)
    return sorted(set(lines) - marked)


class OneWriterTests(unittest.TestCase):
    def test_exactly_one_exception_is_marked(self):
        marked = []
        for path in sorted(APP.rglob("*.py")):
            for i, text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if MARKER in text:
                    marked.append(f"{path.relative_to(_BACKEND).as_posix()}:{i}")
        self.assertEqual(len(marked), 1, "one marked exception is allowed, no more: " + ", ".join(marked))
        self.assertTrue(marked[0].startswith("app/modules/catalog/importing/executor.py:"), marked)

    def test_nothing_writes_the_selling_price_outside_the_entry_point(self):
        offenders = []
        for path in sorted(APP.rglob("*.py")):
            rel = path.relative_to(_BACKEND).as_posix()
            if rel in ALLOWED:
                continue
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            for line in writes_in(tree, source):
                offenders.append(f"{rel}:{line}")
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

    One exception is counted, not read: the purchase receipt's own batch price (`purchases_service.py`,
    `MedicineBatch(selling_price=batch_sell)`), which is a new price entering the shelf and belongs to the
    receipt's guard (#2385, area 3). It is named here so the list of writers stays honest; this test does not
    fix it.
    """
    # TEMPORARY, and it carries its own removal condition.
    #
    # THE CONDITION: this entry comes out when `receive_purchase_order` stops building a MedicineBatch with a
    # price the caller handed it, and sends that price through `price_change_guard.apply_to_batch` instead -
    # the same call the batch endpoint answers to since #2385. That is the whole remedy. Nothing else has to
    # happen first, and nothing else is being waited for.
    #
    # HOW IT REMOVES ITSELF, instead of being remembered:
    #   - `test_a_lot_is_never_built_with_a_price_from_thin_air` fails the moment that call site stops being a
    #     bare price (fixed) or stops existing (moved), because the counted set no longer equals
    #     KNOWN_UNGUARDED. So the fix cannot land and leave this entry behind saying all clear.
    #   - `test_the_remedy_this_exception_waits_for_exists` fails if `apply_to_batch` is renamed or removed,
    #     so the entry cannot outlive the function it waits for and quietly become permanent.
    #
    # A permanent exception for an unguarded write is the guard eating its own tail: it keeps saying "all
    # clear" with the door still open.
    # Keyed by file and enclosing function, not by line: a line number moves the moment anyone edits the file.
    KNOWN_UNGUARDED = {
        ("app/modules/purchasing/purchases_service.py", "receive_purchase_order"):
            "receive: the receipt's batch price, a new price entering the shelf - removed by #2385 area 3, "
            "when this call site goes through apply_to_batch",
    }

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
