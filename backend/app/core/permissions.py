"""Role and permission rules in one place.

Roles (what the owner asked for) - exactly four:
  admin           the owner (labeled "owner" in the UI), sees everything
  pharmacist      any doctor: sells, buys, manages stock, runs and closes shifts
  assistant       pharmacist assistant (also does the old cashier job)
  delivery

Retired roles (cashier, shift_manager, inventory_manager) are merged into the four at startup;
the old role is kept in users.previous_role so the merge can be reversed.

Older code checks roles by name (for example require_roles(["admin", "inventory_manager"])).
To avoid touching every endpoint, a role can behave like another one through ROLE_ALIASES:
a pharmacist passes every check a shift manager or inventory manager passes, an assistant
passes every check a cashier passes. Rules that differ (profit, finance) are written below.
"""
from typing import Optional
import json

ROLES = ("admin", "pharmacist", "assistant", "delivery")

# Old role name -> role it was merged into.
MERGED_ROLES = {"cashier": "assistant", "shift_manager": "pharmacist", "inventory_manager": "pharmacist"}

ROLE_ALIASES = {
    "assistant": {"cashier"},
    "pharmacist": {"shift_manager", "inventory_manager"},
    # The owner account under its older name. is_owner() already treats "owner" as the owner and
    # pages_for() maps it onto the admin page set, but without this alias every endpoint guarded by
    # require_roles(["admin"]) answered it 403, so the owner's own account was refused the settings
    # write and the role matrix.
    "owner": {"admin"},
}

SETTING_ASSISTANT_PURCHASES = "assistant_can_purchase"

# Pages each role may open (the frontend menu is built from this list).
ROLE_PAGES = {
    "admin": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers", "finance",
              "employees", "shifts", "hours", "advances", "rota", "reports", "notifications", "barcodes", "branches", "security", "settings", "digest", "ledger", "payroll", "controlled", "transfers", "stockledger", "recalls", "delivery", "insurance"],
    # The pharmacist absorbs the shift manager and inventory manager: pages are the union of the
    # three old lists (that union adds "employees" to the old pharmacist list).
    "pharmacist": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers",
                   "employees", "shifts", "hours", "reports", "notifications", "barcodes", "controlled", "transfers", "stockledger", "recalls", "delivery"],
    # The assistant sells, helps with medicines and customers, and works shifts (old cashier merged in:
    # pages are the union of the old assistant and old cashier pages, so no existing account loses access).
    "assistant": ["dashboard", "pos", "medicines", "customers", "shifts", "hours", "notifications", "barcodes", "delivery"],
    "delivery": ["dashboard", "hours", "delivery"],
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
    return _apply(user_or_role, "see_profit", is_owner(user_or_role))


def can_see_cost(user_or_role) -> bool:
    """Assistants and cashiers sell without seeing what stock costs; pharmacist and owner see it
    (the owner can still grant see_profit to a single assistant)."""
    return (role_of(user_or_role) not in ("assistant", "cashier", "delivery")) or can_see_profit(user_or_role)


def can_close_shift(user_or_role) -> bool:
    # Every role that works a drawer may open, close and hand over a shift (owner's rule);
    # delivery never works a drawer (its pages are dashboard, hours and delivery). The owner
    # can still grant or deny individual employees through their permission overrides.
    return _apply(user_or_role, "close_shift", role_of(user_or_role) != "delivery")


def can_manage_drawer(user_or_role) -> bool:
    """Drawer money operations (cash-outs) and switch-screen sensitivity stay with the
    roles that managed the drawer before close_shift was widened to every working role."""
    return _apply(user_or_role, "manage_drawer", is_owner(user_or_role) or role_of(user_or_role) in ("shift_manager", "pharmacist"))


def can_see_shift_figures(user_or_role) -> bool:
    """Shift sales figures stay with the roles that managed the drawer before; the wider
    close permission does not widen what a closer sees."""
    return _apply(user_or_role, "see_shift_figures", is_owner(user_or_role) or role_of(user_or_role) in ("shift_manager", "pharmacist"))


def can_see_expected_cash(user_or_role) -> bool:
    """The owner sees the expected drawer amount before closing. Others count the drawer blind."""
    return _apply(user_or_role, "see_expected_cash", is_owner(user_or_role))


def can_purchase(user_or_role, settings: Optional[dict] = None) -> bool:
    role = role_of(user_or_role)
    if is_owner(user_or_role) or role in ("shift_manager", "pharmacist", "inventory_manager"):
        base = True
    elif role == "assistant":
        base = str((settings or {}).get(SETTING_ASSISTANT_PURCHASES, "false")).lower() in ("1", "true", "yes", "on")
    else:
        base = False
    return _apply(user_or_role, "purchases", base)


def permissions_for(user_or_role, settings: Optional[dict] = None) -> dict:
    role = role_of(user_or_role)
    allow, deny = _overrides(user_or_role)
    # admin is being renamed owner: both names get the owner page list.
    page_role = "admin" if role in OWNER_ROLES else role
    pages = [p for p in ROLE_PAGES.get(page_role, ["hours"]) if PAGE_PREFIX + p not in deny]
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
        "manage_staff": _apply(user_or_role, "manage_staff", role in OWNER_ROLES),
        "view_staff": _apply(user_or_role, "view_staff", is_owner(user_or_role) or has_role(user_or_role, "shift_manager")),
        "purchases": can_purchase(user_or_role, settings),
        "finance": _apply(user_or_role, "finance", role in OWNER_ROLES),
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

