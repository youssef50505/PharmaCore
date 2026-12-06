"""Portability: money arithmetic is not done inside a SQL expression.

SQLAlchemy renders `/` as true division, and the two engines do not agree on the shape: the same expression
compiled to `... / CAST(30 AS NUMERIC)` on PostgreSQL and `... / (30 + 0.0)` on SQLite. A division that looks
exact in a SQLite test can therefore land as a rounded figure on the server, and `CAST(x AS INTEGER)` rounds half
away from zero on PostgreSQL where SQLite truncates. A green SQLite run says nothing about PostgreSQL for
arithmetic, so the quotient is computed once, in Python, with Decimal - which is what every money path in this
application already does.

This test keeps it that way. It fails on the two shapes that actually diverge:

  * a division inside a SQL expression: a model column divided by anything, `func.div(...)`, `column(...)`,
    `literal_column(...)` or a SQL function call on either side of a `/`;
  * a CAST to an integer type, as `cast(x, Integer)`, `func.cast(x, Integer)` or `sqlalchemy.cast`.

`ROUND` and every Python-side Decimal division are left alone: ROUND is explicit about what it does on both
engines, and Decimal never reaches the database. A division that is genuinely exact on both engines can stay by
writing `# sql-arith-ok: <reason>` on its line, so the reason lives next to the code instead of in an allowlist
nobody reads.
"""
import ast
import re
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
MARKER = "sql-arith-ok"
INTEGER_TYPES = {"Integer", "INTEGER", "BigInteger", "SmallInteger", "int"}

# Names that only appear in this file as SQL: a model class, or a SQLAlchemy column/function constructor.
SQL_NAMES = {"func", "column", "literal_column", "cast", "text", "literal", "bindparam", "select"}

RENDERING = (
    "PostgreSQL renders this as true division over numeric (the same expression compiles to "
    "`... / CAST(30 AS NUMERIC)`) and `CAST(x AS INTEGER)` rounds half away from zero there, "
    "while SQLite renders `... / (30 + 0.0)` and truncates the cast. "
    "Compute the quotient in Python with Decimal, or use floor()/div, or mark the line "
    "`# sql-arith-ok: <reason>` when the division is exact on both engines."
)


def _model_names(tree: ast.AST) -> set:
    """The names imported from app.models: `SaleItem.quantity` is a SQL column, `item.quantity` is not."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and "models" in node.module:
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def _is_sql(node: ast.AST, models: set) -> bool:
    """Does this expression look like it is evaluated by the database rather than by Python?"""
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "func":
            return True  # func.sum(...), func.coalesce(...): a SQL function, evaluated by the database
        name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
        return name in SQL_NAMES
    if isinstance(node, ast.Attribute):
        base = node.value
        while isinstance(base, ast.Attribute):
            base = base.value
        return isinstance(base, ast.Name) and base.id in models
    return False


def _casts_to_integer(node: ast.Call) -> bool:
    func = node.func
    name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
    if name != "cast" or len(node.args) < 2:
        return False
    target = node.args[1]
    target_name = target.id if isinstance(target, ast.Name) else (
        target.attr if isinstance(target, ast.Attribute) else "")
    return target_name in INTEGER_TYPES


class SqlArithmeticIsPortable(unittest.TestCase):
    def violations(self, path: Path, source: str):
        """(line, column, reason) for every SQL division or integer cast in one module."""
        tree = ast.parse(source, filename=str(path))
        models = _model_names(tree)
        lines = source.splitlines()
        found = []
        for node in ast.walk(tree):
            reason = None
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                if _is_sql(node.left, models) or _is_sql(node.right, models):
                    reason = "division inside a SQL expression"
            elif isinstance(node, ast.Call) and _casts_to_integer(node):
                reason = "CAST to an integer type inside SQL"
            if reason is None:
                continue
            line = lines[node.lineno - 1] if node.lineno - 1 < len(lines) else ""
            if MARKER in line:
                continue
            found.append((node.lineno, node.col_offset, reason, line.strip()))
        return found

    def test_no_sql_division_or_integer_cast(self):
        hits = []
        for path in sorted(APP.rglob("*.py")):
            for line, column, reason, text in self.violations(path, path.read_text()):
                hits.append(f"{path.relative_to(APP.parent)}:{line}:{column + 1}: {reason}\n"
                            f"    {text}\n    {RENDERING}")
        self.assertEqual(hits, [], "SQL arithmetic does not survive the trip from SQLite to PostgreSQL:\n\n"
                                   + "\n\n".join(hits))

    def test_the_marker_is_honoured_and_the_check_still_bites(self):
        """The escape hatch works, and the shapes it is escaping from are still caught."""
        source = (
            "from app.models import SaleItem\n"
            "from sqlalchemy import Integer, func\n"
            "\n"
            "def q(db, pack):\n"
            "    db.query(func.sum(SaleItem.quantity) / pack)\n"
            "    db.query(SaleItem.line_total / SaleItem.quantity)\n"
            "    db.query(func.cast(SaleItem.quantity, Integer))\n"
            "    db.query((SaleItem.loose_units - SaleItem.loose_units % pack) / pack)  # sql-arith-ok: exact multiple\n"
            "    db.query(SaleItem.quantity / 2)\n"
        )
        found = self.violations(Path("synthetic.py"), source)
        reasons = [(line, reason) for line, _column, reason, _text in found]
        self.assertEqual(
            reasons,
            [(5, "division inside a SQL expression"),
             (6, "division inside a SQL expression"),
             (7, "CAST to an integer type inside SQL"),
             (9, "division inside a SQL expression")],
            "the guard must catch SQL division and integer casts, and must honour the marker on line 8")


if __name__ == "__main__":
    unittest.main()
