"""Architectural boundary and layout guards for the PharmaCore Modular Monolith."""
import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent / "app"
BACKEND_ROOT = APP_ROOT.parent
REPO_ROOT = BACKEND_ROOT.parent


def _imports_in(py_file: Path) -> list[str]:
    tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            prefix = "." * node.level
            found.append(f"{prefix}{node.module}")
    return found


def test_app_root_is_clean():
    top_py = sorted(p.name for p in APP_ROOT.glob("*.py"))
    assert top_py == ["__init__.py", "main.py"], f"Unexpected flat files in app/: {top_py}"
    assert not (APP_ROOT / "routers").exists(), "Legacy app/routers directory must not exist"
    for pkg in ("api", "core", "shared", "models", "schemas", "modules"):
        assert (APP_ROOT / pkg).is_dir(), f"Missing package directory app/{pkg}"


def test_path_depths_resolve_to_real_directories():
    from app.core.database import BASE_DIR
    from app.modules.platform import go_live, safe_upgrade, system_status
    from app.shared import services

    assert BASE_DIR.resolve() == BACKEND_ROOT.resolve()
    assert go_live.DOCS.resolve() == (REPO_ROOT / "docs").resolve()
    assert safe_upgrade.ROOT.resolve() == BACKEND_ROOT.resolve()
    assert services._FONT_DIR.resolve().is_dir()
    state = system_status.migration_state()
    assert state["state"] in {"up_to_date", "pending", "not_tracked"}
    assert state["head"]


def test_core_shared_models_schemas_never_import_modules():
    allowed_runtime_hooks = {("core/security.py", "app.modules.auth.sessions")}
    violations: list[str] = []
    for layer in ("core", "shared", "models", "schemas"):
        layer_dir = APP_ROOT / layer
        for py in sorted(layer_dir.rglob("*.py")):
            rel = py.relative_to(APP_ROOT).as_posix()
            for mod in _imports_in(py):
                if (mod == "app.modules" or mod.startswith("app.modules.")) and (rel, mod) not in allowed_runtime_hooks:
                    violations.append(f"{rel} -> {mod}")
    assert violations == [], f"Layering violations: {violations}"
