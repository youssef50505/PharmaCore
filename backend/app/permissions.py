"""Role and permission rules in one place.

Roles (what the owner asked for):
  admin           owner / general manager, sees everything
  shift_manager   doctor in charge of a shift
  pharmacist      regular doctor on shift
  assistant       pharmacist assistant (also does the cashier job; there is no separate cashier role anymore)
  delivery
  inventory_manager (kept from v1.0)

Older code checks roles by name (for example require_roles(["admin", "pharmacist"])).
To avoid touching every endpoint, a role can behave like another one through ROLE_ALIASES:
a shift manager passes every check a pharmacist passes, an assistant passes every check a cashier passes
(the "cashier" name is only kept in those checks; accounts that still have the old cashier role are moved to assistant at startup).
Rules that differ (profit, finance, closing a shift) are written with explicit roles below.
"""
from typing import Iterable, Optional
import json

ROLES = ("admin", "shift_manager", "pharmacist", "assistant", "delivery", "inventory_manager")

# Old role name -> role it was merged into.
MERGED_ROLES = {"cashier": "assistant"}

ROLE_ALIASES = {
    "shift_manager": {"pharmacist"},
    "assistant": {"cashier"},
}

SETTING_ASSISTANT_PURCHASES = "assistant_can_purchase"

# Pages each role may open (the frontend menu is built from this list).
ROLE_PAGES = {
    "admin": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers", "finance",
              "employees", "shifts", "hours", "advances", "rota", "reports", "notifications", "barcodes", "branches", "security", "settings", "digest"],
    "shift_manager": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers",
                      "employees", "shifts", "hours", "reports", "notifications", "barcodes"],
    "pharmacist": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers",
                   "shifts", "hours", "reports", "notifications", "barcodes"],
    # The assistant sells, helps with medicines and customers, and works shifts (old cashier merged in:
    # pages are the union of the old assistant and old cashier pages, so no existing account loses access).
    "assistant": ["dashboard", "pos", "medicines", "customers", "shifts", "hours", "notifications", "barcodes"],
    "inventory_manager": ["dashboard", "medicines", "inventory", "expirations", "suppliers", "customers",
                          "hours", "reports", "notifications", "barcodes"],
    "delivery": ["dashboard", "hours"],
}


OWNER_ROLES = ("admin", "owner")


def is_owner(user_or_role) -> bool:
    """The unrestricted account. Roles are being renamed (admin -> owner), so check both."""
    return role_of(user_or_role) in OWNER_ROLES


def role_of(user_or_role) -> str:
    return user_or_role if isinstance(user_or_role, str) else (getattr(user_or_role, "role", "") or "")


def effective_roles(user_or_role) -> set:
    role = role_of(user_or_role)
    return {role} | ROLE_ALIASES.get(role, set())


def has_role(user_or_role, *allowed: str) -> bool:
    return bool(effective_roles(user_or_role) & set(allowed))


def can_see_profit(user_or_role) -> bool:
    """Only the owner sees pharmacy profit, cost and stock value (unless overridden per user)."""
    return _apply(user_or_role, "see_profit", role_of(user_or_role) == "admin")


def can_close_shift(user_or_role) -> bool:
    # Any role that works a shift may close it (owner's rule); the owner can still
    # deny specific employees through their permission overrides.
    return _apply(user_or_role, "close_shift", True)


def can_manage_drawer(user_or_role) -> bool:
    """Drawer money operations (cash-outs) and switch-screen sensitivity stay with the
    roles that managed the drawer before close_shift was widened to every working role."""
    return _apply(user_or_role, "manage_drawer", role_of(user_or_role) in ("admin", "shift_manager", "pharmacist"))


def can_see_shift_figures(user_or_role) -> bool:
    """Shift sales figures stay with the roles that managed the drawer before; the wider
    close permission does not widen what a closer sees."""
    return _apply(user_or_role, "see_shift_figures", role_of(user_or_role) in ("admin", "shift_manager", "pharmacist"))


def can_see_expected_cash(user_or_role) -> bool:
    """The owner sees the expected drawer amount before closing. Others count the drawer blind."""
    return _apply(user_or_role, "see_expected_cash", role_of(user_or_role) == "admin")


def can_purchase(user_or_role, settings: Optional[dict] = None) -> bool:
    role = role_of(user_or_role)
    if role in ("admin", "shift_manager", "pharmacist", "inventory_manager"):
        base = True
    elif role == "assistant":
        base = str((settings or {}).get(SETTING_ASSISTANT_PURCHASES, "false")).lower() in ("1", "true", "yes", "on")
    else:
        base = False
    return _apply(user_or_role, "purchases", base)


def permissions_for(user_or_role, settings: Optional[dict] = None) -> dict:
    role = role_of(user_or_role)
    allow, deny = _overrides(user_or_role)
    pages = [p for p in ROLE_PAGES.get(role, ["hours"]) if PAGE_PREFIX + p not in deny]
    for key in sorted(allow):
        if key.startswith(PAGE_PREFIX):
            page = key[len(PAGE_PREFIX):]
            if page in ALL_PAGES and page not in pages:
                pages.append(page)
    caps = {
        "see_profit": can_see_profit(user_or_role),
        "close_shift": can_close_shift(user_or_role),
        "manage_drawer": can_manage_drawer(user_or_role),
        "see_expected_cash": can_see_expected_cash(user_or_role),
        "manage_staff": _apply(user_or_role, "manage_staff", role == "admin"),
        "view_staff": _apply(user_or_role, "view_staff", role in ("admin", "shift_manager")),
        "purchases": can_purchase(user_or_role, settings),
        "finance": _apply(user_or_role, "finance", role == "admin"),
    }
    # A granted capability opens its menu page too (unless that page was explicitly denied).
    for cap, page in CAP_IMPLIED_PAGE.items():
        if caps[cap] and page not in pages and PAGE_PREFIX + page not in deny:
            pages.insert(0, page)
    return {"pages": pages, **caps}


def valid_role(role: str) -> bool:
    return role in ROLES


# ---------------------------------------------------------------------------
# Per-employee permission overrides
# ---------------------------------------------------------------------------
# On top of the role defaults above, the owner can grant (allow) or take away
# (deny) single permissions for one employee from the staff page. Keys are
# capability names ("see_profit", "finance", ...) or pages ("page:pos", ...).
# Deny always beats allow, allow beats the role default.

CAPABILITIES = ("see_profit", "close_shift", "see_expected_cash", "manage_staff", "view_staff", "purchases", "finance")

PAGE_PREFIX = "page:"
ALL_PAGES = sorted({p for pages in ROLE_PAGES.values() for p in pages} | {"hours"})
OVERRIDE_KEYS = frozenset(CAPABILITIES) | {PAGE_PREFIX + p for p in ALL_PAGES}

# Capabilities that imply a menu page when granted as an override.
CAP_IMPLIED_PAGE = {"finance": "finance", "manage_staff": "employees", "view_staff": "employees", "purchases": "suppliers"}


def parse_override_list(raw) -> set:
    """Read a stored JSON list of override keys, dropping anything unknown."""
    if not raw:
        return set()
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return set()
    if not isinstance(data, list):
        return set()
    return {str(k) for k in data if str(k) in OVERRIDE_KEYS}


def _overrides(user_or_role) -> tuple:
    """(allow set, deny set) for a User object; empty for a plain role string."""
    if isinstance(user_or_role, str):
        return set(), set()
    return (
        parse_override_list(getattr(user_or_role, "perm_allow", None)),
        parse_override_list(getattr(user_or_role, "perm_deny", None)),
    )


def _apply(user_or_role, key: str, base: bool) -> bool:
    allow, deny = _overrides(user_or_role)
    if key in deny:
        return False
    if key in allow:
        return True
    return base

