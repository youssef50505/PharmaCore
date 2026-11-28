"""One-shot codemod for the modular-monolith reorganisation of backend/app.

Rewrites every import of an old flat module (``app.X``) or old router (``app.routers.X``) to its new dotted
location. Handles ``from app.X import``, ``import app.X as y``, ``from app import a, b``,
``from app.routers import a, b``, app-internal relative imports (resolved against the file's OLD location) and
dotted names inside string literals (mock.patch targets, ``python -c`` snippets).

Usage (from the repo root or backend/): python backend/scripts/dev/codemod_imports.py [--check] [paths...]
``--moves`` prints the ``git mv`` plan instead (old path -> new path, relative to backend/).
"""
from __future__ import annotations

import ast
import io
import re
import sys
import tokenize
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent

# --- domain layout ------------------------------------------------------------------------------------------
# flat app/<name>.py -> package location (logic files)
CORE = ["database", "db_constraints", "concurrency", "clock", "envvars", "config_checks", "logging_setup",
        "requestctx", "errors", "i18n", "idempotency", "monthcheck", "migration_helpers", "security",
        "permissions", "guards", "attribution"]
SHARED = ["services", "dedupe", "search", "search_indexes"]
# domain -> (router files from app/routers (new name optional via "old=new"), logic files from app/)
MODULES = {
    "auth": (["auth_api", "sessions_api", "quick_switch", "setup"], ["sessions", "session_hooks"]),
    "catalog": (["medicines_api", "clinical_api"], ["gs1", "clinical"]),
    "inventory": (["inventory_api", "branches", "shortages"], []),
    "pos": (["pos_sales_api", "returns", "shifts", "daily_closing"], []),
    "purchasing": (["suppliers_api", "purchases_api"], []),
    "customers": (["customers_api"], []),
    "finance": (["finance_api", "einvoice_api"], ["accounting", "einvoice"]),
    "hr": (["users", "attendance", "attendance_report", "session_hours=session_hours_router", "leaves",
            "advances", "rota"], ["session_hours", "payslip"]),
    "analytics": (["dashboard_api", "reports", "report_extras", "owner_kpi"], ["report_export"]),
    "platform": (["settings_api", "notifications", "audit", "backup_api", "system_status=system_status_router",
                  "data_export=data_export_router"],
                 ["settings_rules", "alerts", "backups", "pg_restore_errors", "system_status", "data_export",
                  "integrity", "go_live", "safe_upgrade", "seed", "diagnostics"]),
}
API_AGGREGATORS = ["core", "operations"]


def build_map() -> dict[str, str]:
    m: dict[str, str] = {}
    for n in CORE:
        m[f"app.{n}"] = f"app.core.{n}"
    for n in SHARED:
        m[f"app.{n}"] = f"app.shared.{n}"
    for dom, (routers, logic) in MODULES.items():
        for spec in routers:
            old, _, new = spec.partition("=")
            m[f"app.routers.{old}"] = f"app.modules.{dom}.api.{new or old}"
        for n in logic:
            m[f"app.{n}"] = f"app.modules.{dom}.{n}"
    for n in API_AGGREGATORS:
        m[f"app.routers.{n}"] = f"app.api.{n}"
    return m


MAP = build_map()
INVERSE = {v: k for k, v in MAP.items()}
FIXED = {"app", "app.main", "app.models", "app.schemas"}  # not moved (models/schemas become packages)


def dotted_to_rel(dotted: str) -> str:
    return dotted[len("app."):].replace(".", "/") + ".py"


def old_module_of(path: Path) -> str | None:
    """Old dotted module name for a file that lives under backend/app (after or before the move)."""
    try:
        rel = path.resolve().relative_to(BACKEND)
    except ValueError:
        return None
    parts = list(rel.with_suffix("").parts)
    if parts[0] != "app":
        return None
    if parts[-1] == "__init__":
        parts = parts[:-1]
    dotted = ".".join(parts)
    return INVERSE.get(dotted, dotted)


def is_package_file(path: Path) -> bool:
    return path.name == "__init__.py"


def resolve_from(node: ast.ImportFrom, path: Path) -> str | None:
    if node.level == 0:
        return node.module
    old = old_module_of(path)
    if old is None:
        return None
    base = old.split(".")
    if not is_package_file(path):
        base = base[:-1]
    base = base[: len(base) - (node.level - 1)]
    return ".".join(base + ([node.module] if node.module else []))


def render_names(names: list[tuple[str, str | None]]) -> str:
    return ", ".join(n if a is None else f"{n} as {a}" for n, a in names)


def rewrite_from(node: ast.ImportFrom, path: Path, problems: list[str]) -> str | None:
    mod = resolve_from(node, path)
    if mod is None or not (mod == "app" or mod.startswith("app.")):
        return None
    groups: dict[str, list[tuple[str, str | None]]] = {}
    for a in node.names:
        cand = f"{mod}.{a.name}"
        if a.name != "*" and cand in MAP:
            new = MAP[cand]
            parent, _, leaf = new.rpartition(".")
            alias = a.asname or (a.name if leaf != a.name else None)
            groups.setdefault(parent, []).append((leaf, alias))
        elif mod in MAP:
            groups.setdefault(MAP[mod], []).append((a.name, a.asname))
        elif mod in ("app.routers",):
            problems.append(f"{path}:{node.lineno}: unresolved name {a.name!r} from app.routers")
            groups.setdefault(mod, []).append((a.name, a.asname))
        else:
            groups.setdefault(mod, []).append((a.name, a.asname))
    # nothing moved and written absolute already -> leave untouched
    if node.level == 0 and list(groups) == [mod] and len(node.names) == len(groups[mod]) and \
            all(g == (a.name, a.asname) for g, a in zip(groups[mod], node.names)):
        return None
    indent = " " * node.col_offset
    out = []
    for parent, names in groups.items():
        line = f"from {parent} import {render_names(names)}"
        if len(indent) + len(line) > 110:
            inner = "".join(f"{indent}    {n if a is None else f'{n} as {a}'},\n" for n, a in names)
            line = f"from {parent} import (\n{inner}{indent})"
        out.append(line)
    return f"\n{indent}".join(out)


def rewrite_import(node: ast.Import, path: Path, problems: list[str]) -> str | None:
    changed = False
    parts = []
    for a in node.names:
        new = a.name
        for old in sorted(MAP, key=len, reverse=True):
            if a.name == old or a.name.startswith(old + "."):
                new = MAP[old] + a.name[len(old):]
                changed = True
                break
        if a.name != new and not a.asname:
            problems.append(f"{path}:{node.lineno}: `import {a.name}` without alias needs manual review")
        parts.append(new if a.asname is None else f"{new} as {a.asname}")
    if not changed:
        return None
    return "import " + ", ".join(parts)


_STR_RE = re.compile(r"(?<![\w.])app\.(?:routers\.)?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")


def rewrite_dotted_in_string(text: str) -> str:
    def sub(m: re.Match) -> str:
        s = m.group(0)
        parts = s.split(".")
        # longest matching prefix
        for i in range(len(parts), 1, -1):
            cand = ".".join(parts[:i])
            if cand in MAP:
                return ".".join([MAP[cand]] + parts[i:])
        return s

    return _STR_RE.sub(sub, text)


def line_offsets(src: str) -> list[int]:
    offs = [0]
    for line in src.splitlines(keepends=True):
        offs.append(offs[-1] + len(line))
    return offs


def transform(path: Path, src: str, problems: list[str]) -> str:
    edits: list[tuple[int, int, str]] = []
    # ast works on characters; convert (line, col) via utf8-aware helper
    lines = src.splitlines(keepends=True)

    def pos(lineno: int, col: int) -> int:
        line = lines[lineno - 1]
        # ast col_offset is in utf-8 bytes
        return sum(len(l) for l in lines[: lineno - 1]) + len(line.encode("utf-8")[:col].decode("utf-8"))

    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            new = (rewrite_from if isinstance(node, ast.ImportFrom) else rewrite_import)(node, path, problems)
            if new is not None:
                start = pos(node.lineno, node.col_offset)
                end = pos(node.end_lineno, node.end_col_offset)
                edits.append((start, end, new))
    # string literals (incl. docstrings and f-string text)
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type in (tokenize.STRING, getattr(tokenize, "FSTRING_MIDDLE", -1)):
                new = rewrite_dotted_in_string(tok.string)
                if new != tok.string:
                    start = sum(len(l) for l in lines[: tok.start[0] - 1]) + tok.start[1]
                    end = sum(len(l) for l in lines[: tok.end[0] - 1]) + tok.end[1]
                    edits.append((start, end, new))
    except tokenize.TokenError:
        pass
    # drop string edits nested in import edits, apply from the back
    edits.sort(key=lambda e: (e[0], -e[1]))
    kept: list[tuple[int, int, str]] = []
    for e in edits:
        if kept and e[0] < kept[-1][1]:
            continue
        kept.append(e)
    for s, e, new in reversed(kept):
        src = src[:s] + new + src[e:]
    return src


def iter_files(roots: list[Path]):
    skip = {".venv", "node_modules", "__pycache__", ".git"}
    for r in roots:
        if r.is_file():
            yield r
            continue
        for p in r.rglob("*.py"):
            if not skip.intersection(p.parts):
                yield p


def main(argv: list[str]) -> int:
    if "--moves" in argv:
        for old, new in sorted(MAP.items()):
            print(old, "->", new)
        return 0
    check = "--check" in argv
    args = [a for a in argv if not a.startswith("--")]
    roots = [Path(a) for a in args] or [BACKEND / "app", BACKEND / "tests", BACKEND / "migrations",
                                         BACKEND / "scripts", REPO / "scripts"]
    problems: list[str] = []
    changed = 0
    for p in iter_files([r for r in roots if r.exists()]):
        if p.resolve() == Path(__file__).resolve():
            continue
        src = p.read_text(encoding="utf-8")
        try:
            new = transform(p, src, problems)
        except SyntaxError as exc:
            problems.append(f"{p}: syntax error {exc}")
            continue
        if new != src:
            changed += 1
            if not check:
                p.write_text(new, encoding="utf-8", newline="")
    print(f"changed {changed} file(s)")
    for pr in problems:
        print("PROBLEM:", pr)
    return 1 if (check and changed) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
