"""Thin routers, services below them: router files stay small and contain no data access, and no service module
imports a router package (the old `api/operations` import cycles are gone)."""
import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent / "app"
MAX_ROUTER_LINES = 500
# Routers that still hold logic. Each entry is a debt with an owner; the list may only shrink.
KNOWN_FAT_ROUTERS = set()
THIN_ROUTERS = [
    "catalog/api/medicines_api.py",
    "pos/api/shifts.py",
    "pos/api/pos_sales_api.py",
    "purchasing/api/purchases_api.py",
    "purchasing/api/suppliers_api.py",
    "inventory/api/inventory_api.py",
    "pos/api/returns.py",
    "inventory/api/branches.py",
    "customers/api/customers_api.py",
    "finance/api/finance_api.py",
    "inventory/api/shortages.py",
    "analytics/api/dashboard_api.py",
    "analytics/api/reports.py",
    "hr/api/attendance.py",
    "hr/api/attendance_report.py",
    "hr/api/rota.py",
    "hr/api/users.py",
    "hr/api/advances.py",
    "hr/api/leaves.py",
    "catalog/api/clinical_api.py",
    "analytics/api/report_extras.py",
    "analytics/api/owner_kpi.py",
    "platform/api/audit.py",
    "finance/api/einvoice_api.py",
    "platform/api/settings_api.py",
    "auth/api/sessions_api.py",
    "auth/api/quick_switch.py",
    "auth/api/auth_api.py",
    "auth/api/setup.py",
    "finance/api/ledger_api.py",
    "pos/api/delivery.py",
    "purchasing/api/supplier_prices_api.py",
    "hr/api/payroll_run.py",
    "platform/api/notifications.py",
    "catalog/api/controlled_api.py",
    "eptts/api/eptts_api.py",
    "hr/api/session_hours_router.py",
    "platform/api/system_status_router.py",
    "pos/api/insurance_api.py",
    "pos/api/held.py",
    "platform/api/license_api.py",
    "platform/api/data_export_router.py",
    "pos/api/daily_closing.py",
    "platform/api/backup_api.py",
    "catalog/api/catalog_import_api.py",
    "contacts/api/contacts_import_api.py",
]
# Service -> router imports that still exist. The list may only shrink; it is empty now.
KNOWN_SERVICE_TO_ROUTER: set[tuple[str, str]] = set()
DB_CALLS = {"query", "execute", "add", "commit", "flush", "delete", "rollback"}


def _modules_imported(py: Path) -> list[str]:
    out = []
    for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.append(node.module)
            out.extend(f"{node.module}.{a.name}" for a in node.names)
        elif isinstance(node, ast.Import):
            out.extend(a.name for a in node.names)
    return out


def test_routers_stay_under_the_line_limit():
    too_long = []
    for py in (APP_ROOT / "modules").glob("*/api/*.py"):
        rel = py.relative_to(APP_ROOT / "modules").as_posix()
        if rel in KNOWN_FAT_ROUTERS:
            continue
        n = len(py.read_text(encoding="utf-8").splitlines())
        if n >= MAX_ROUTER_LINES:
            too_long.append(f"{rel} ({n} lines)")
    assert too_long == [], too_long


def test_thin_routers_do_no_data_access():
    offenders = []
    for rel in THIN_ROUTERS:
        tree = ast.parse((APP_ROOT / "modules" / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in DB_CALLS and isinstance(node.value, ast.Name) and node.value.id == "db":
                offenders.append(f"{rel}:{node.lineno} db.{node.attr}")
    assert offenders == [], offenders


def test_no_service_imports_a_router_package():
    violations = []
    for py in (APP_ROOT / "modules").rglob("*.py"):
        if "api" in py.parts:
            continue
        for mod in _modules_imported(py):
            if mod.startswith("app.api") or (mod.startswith("app.modules.") and ".api." in mod + "."):
                rel = py.relative_to(APP_ROOT).as_posix()
                if any(rel == r and mod.startswith(m) for r, m in KNOWN_SERVICE_TO_ROUTER):
                    continue
                violations.append(f"{rel} -> {mod}")
    assert violations == [], violations


def test_core_access_guards_live_in_core():
    from app.core import access

    assert callable(access.require_page) and callable(access.require_own_branch)
