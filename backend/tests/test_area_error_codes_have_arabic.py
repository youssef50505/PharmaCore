"""Every refusal these modules raise has Arabic for the pharmacist, or the screen shows English.

A refusal that arrives as the server's English sentence with no next step is a defect for an Arabic-first
pharmacy: the person at the counter cannot act on it. The inventory, catalog and purchasing modules raise
their refusals with an `ApiError(status, "<code>", message)`; the screen translates by `code` through
`frontend/src/shared/api/inventoryErrors.ts`.

This test fails when a code raised in these modules has neither Arabic in its own message nor an entry in
that map, so a new code cannot reach a counter months later without its two sentences. It reads the frontend
map as text - a plain `code: [ar, en]` table - so no build step is needed here.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_MODULES = ROOT / "backend" / "app" / "modules"
FRONTEND_MAP = ROOT / "frontend" / "src" / "shared" / "api" / "inventoryErrors.ts"
_MAP_MARKER = "export const INVENTORY_ERRORS"
MODULES = ("inventory", "catalog", "purchasing")

_ARABIC = re.compile(r"[\u0600-\u06FF]")


def _raised_codes():
    """code -> (file, has Arabic in its own message) for every ApiError call with a literal code."""
    found = {}
    for module in MODULES:
        for path in sorted((BACKEND_MODULES / module).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "ApiError"):
                    continue
                if len(node.args) < 2 or not isinstance(node.args[1], ast.Constant):
                    continue  # a computed code: not something a screen can map by name
                code = node.args[1].value
                if not isinstance(code, str):
                    continue
                message_nodes = list(node.args[2:]) + [kw.value for kw in node.keywords]
                text = " ".join(ast.unparse(n) for n in message_nodes)
                has_arabic = bool(_ARABIC.search(text))
                previous = found.get(code)
                # one call site with Arabic is enough: the person reads the message it actually produced
                found[code] = (str(path.relative_to(ROOT)), has_arabic or bool(previous and previous[1]))
    return found


def _map_file():
    """The table the screen reads, found by its own marker.

    Not pinned to one path: a refactor that moves the file and updates the import is harmless, and a guard that
    fails on it gets deleted by the next person. Found by marker, the guard still cannot be defeated by quietly
    dropping the table - then there is no file to find, and this fails with that message.
    """
    if FRONTEND_MAP.exists():
        return FRONTEND_MAP
    candidates = sorted(p for p in (ROOT / "frontend" / "src").rglob("*.ts") if _MAP_MARKER in p.read_text(encoding="utf-8"))
    assert len(candidates) == 1, (
        "cannot find the table that translates these codes: expected "
        f"{FRONTEND_MAP.relative_to(ROOT)} or one file under frontend/src declaring `{_MAP_MARKER}`, "
        f"found {[str(c.relative_to(ROOT)) for c in candidates]}"
    )
    return candidates[0]


def _frontend_codes():
    text = _map_file().read_text(encoding="utf-8")
    return set(re.findall(r"^\s{2}([a-z0-9_]+):\s*\[", text, re.M))


def test_every_raised_code_speaks_arabic():
    raised = _raised_codes()
    mapped = _frontend_codes()
    assert len(raised) > 50, f"only {len(raised)} codes found: the scan is not reading the modules"
    missing = sorted(code for code, (_f, has_arabic) in raised.items() if not has_arabic and code not in mapped)
    assert not missing, (
        "these refusals reach an Arabic-first pharmacist in English with no next step - add them to "
        f"{_map_file().relative_to(ROOT)} (or give the message Arabic): "
        + ", ".join(f"{c} ({raised[c][0]})" for c in missing)
    )


def test_the_map_has_no_entry_for_a_code_nothing_raises():
    """A stale entry is dead weight that hides a rename: the code that moved shows English again."""
    raised = set(_raised_codes())
    orphans = sorted(code for code in _frontend_codes() if code not in raised)
    assert not orphans, f"map entries no module raises any more: {', '.join(orphans)}"
