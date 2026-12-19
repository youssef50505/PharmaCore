"""Every refusal the inventory, catalog and purchasing modules raise reaches the pharmacist in Arabic.

Two mechanisms already exist, and a new message has to use one of them:

1. the message carries Arabic itself (the csv_* and branch_* families do), or
2. `app/core/i18n.py` translates it: `localize_detail` sits in the HTTP exception handler
   (`app/core/errors.py:113`) and runs `translate_detail` on the `detail` whenever the request asks for
   Arabic, which the app always does (`frontend/src/shared/api/api.ts:84` sends `Accept-Language: ar`
   unless the UI is English).

The guard that was already there, `test_catalog_covers_every_static_detail`, reads only static `"..."` literals
with a regex, so an f-string - the messages that carry a batch number, a row number or a count - was invisible
to it. Three `batch_recalled` messages lived in that blind spot and reached the counter in English. This test
reads the message as the AST gives it: literal parts kept, each placeholder filled with values a real call can
produce, so a message with numbers is checked the way a cashier meets it.
"""
import ast
import itertools
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.i18n import translate_detail  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MODULES = ("inventory", "catalog", "purchasing")
ARABIC = re.compile(r"[\u0600-\u06FF]")

# values a real call produces: a bare count, a counted noun, a batch number, a status word, a date
SAMPLES = ("7", "2 boxes", "3 tablets", "L-9", "active", "2026-01-31")
MAX_PLACEHOLDERS = 4


def _messages():
    """(code, file, parts) per ApiError with a literal code; a part is the literal text or None for a placeholder."""
    found = []
    for module in MODULES:
        for path in sorted((ROOT / "app" / "modules" / module).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "ApiError"):
                    continue
                if len(node.args) < 2 or not isinstance(node.args[1], ast.Constant):
                    continue
                code = node.args[1].value
                if not isinstance(code, str):
                    continue
                arg = node.args[2] if len(node.args) > 2 else next((k.value for k in node.keywords if k.arg in ("message", "detail")), None)
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    parts = [arg.value]
                elif isinstance(arg, ast.JoinedStr):
                    parts = [v.value if isinstance(v, ast.Constant) else None for v in arg.values]
                else:
                    continue
                found.append((code, str(path.relative_to(ROOT)), parts))
    return found


def _reaches_arabic(parts):
    if any(isinstance(p, str) and ARABIC.search(p) for p in parts):
        return True
    holes = sum(1 for p in parts if p is None)
    if holes > MAX_PLACEHOLDERS:
        return False
    for combo in itertools.product(SAMPLES, repeat=holes):
        filler = iter(combo)
        text = "".join(p if isinstance(p, str) else next(filler) for p in parts)
        if translate_detail(text) != text:
            return True
    return False


def test_the_scan_sees_the_modules():
    """A scan that finds nothing proves nothing: the modules are full of refusals."""
    codes = {code for code, _f, _p in _messages()}
    assert len(codes) > 80, f"only {len(codes)} codes found: the scan is not reading the modules"


def test_every_refusal_reaches_the_counter_in_arabic():
    missing = sorted({(code, f) for code, f, parts in _messages() if not _reaches_arabic(parts)})
    assert not missing, (
        "these refusals reach an Arabic-first pharmacist in English - give the message Arabic, or add a rule "
        "to app/core/i18n.py that keeps its numbers: " + ", ".join(f"{c} ({f})" for c, f in missing)
    )


def test_a_recalled_lot_names_the_lot_in_arabic():
    """The batch number is the one thing the person has to act on: it stays in the sentence."""
    assert translate_detail("Lot L-9 is under an open recall and cannot be added.") == "التشغيلة L-9 عليها سحب من السوق مفتوح ومينفعش تتضاف."
    imported = translate_detail("Row 3: lot L-9 is under an open recall and cannot be added. Nothing was imported.")
    assert "L-9" in imported and "3" in imported and ARABIC.search(imported)
    opening = translate_detail("Lot L-9 is under an open recall and cannot be added as opening stock. Nothing was imported.")
    assert "L-9" in opening and ARABIC.search(opening)
    for text in (imported, opening):
        assert "Nothing was imported" not in text
