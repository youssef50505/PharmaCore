"""Role and permission rules in one place.

Roles (what the owner asked for):
  admin           owner / general manager, sees everything
  shift_manager   doctor in charge of a shift
  pharmacist      regular doctor on shift
  assistant       pharmacist assistant
  cashier
  delivery
  inventory_manager (kept from v1.0)

Older code checks roles by name (for example require_roles(["admin", "pharmacist"])).
To avoid touching every endpoint, a role can behave like another one through ROLE_ALIASES:
a shift manager passes every check a pharmacist passes, an assistant passes every check a cashier passes.
Rules that differ (profit, finance, closing a shift) are written with explicit roles below.
"""
from typing import Iterable, Optional

ROLES = ("admin", "shift_manager", "pharmacist", "assistant", "cashier", "delivery", "inventory_manager")

ROLE_ALIASES = {
    "shift_manager": {"pharmacist"},
    "assistant": {"cashier"},
}

SETTING_ASSISTANT_PURCHASES = "assistant_can_purchase"

# Pages each role may open (the frontend menu is built from this list).
ROLE_PAGES = {
    "admin": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers", "finance",
              "employees", "shifts", "hours", "reports", "notifications", "barcodes", "branches", "security", "settings"],
    "shift_manager": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers",
                      "employees", "shifts", "hours", "reports", "notifications", "barcodes"],
    "pharmacist": ["dashboard", "pos", "medicines", "inventory", "expirations", "suppliers", "customers",
                   "shifts", "hours", "reports", "notifications", "barcodes"],
    "assistant": ["pos", "medicines", "customers", "shifts", "hours", "notifications", "barcodes"],
    "cashier": ["pos", "customers", "shifts", "hours", "notifications"],
    "inventory_manager": ["dashboard", "medicines", "inventory", "expirations", "suppliers", "customers",
                          "hours", "reports", "notifications", "barcodes"],
    "delivery": ["hours"],
}


def role_of(user_or_role) -> str:
    return user_or_role if isinstance(user_or_role, str) else (getattr(user_or_role, "role", "") or "")


def effective_roles(user_or_role) -> set:
    role = role_of(user_or_role)
    return {role} | ROLE_ALIASES.get(role, set())


def has_role(user_or_role, *allowed: str) -> bool:
    return bool(effective_roles(user_or_role) & set(allowed))


def can_see_profit(user_or_role) -> bool:
    """Only the owner sees pharmacy profit, cost and stock value."""
    return role_of(user_or_role) == "admin"


def can_close_shift(user_or_role) -> bool:
    return role_of(user_or_role) in ("admin", "shift_manager", "pharmacist")


def can_see_expected_cash(user_or_role) -> bool:
    """The owner sees the expected drawer amount before closing. Others count the drawer blind."""
    return role_of(user_or_role) == "admin"


def can_purchase(user_or_role, settings: Optional[dict] = None) -> bool:
    role = role_of(user_or_role)
    if role in ("admin", "shift_manager", "pharmacist", "inventory_manager"):
        return True
    if role == "assistant":
        return str((settings or {}).get(SETTING_ASSISTANT_PURCHASES, "false")).lower() in ("1", "true", "yes", "on")
    return False


def permissions_for(user_or_role, settings: Optional[dict] = None) -> dict:
    role = role_of(user_or_role)
    pages = list(ROLE_PAGES.get(role, ["hours"]))
    purchases = can_purchase(role, settings)
    if purchases and "suppliers" not in pages:
        pages.insert(0, "suppliers")
    return {
        "pages": pages,
        "see_profit": can_see_profit(role),
        "close_shift": can_close_shift(role),
        "see_expected_cash": can_see_expected_cash(role),
        "manage_staff": role == "admin",
        "view_staff": role in ("admin", "shift_manager"),
        "purchases": purchases,
        "finance": role == "admin",
    }


def valid_role(role: str) -> bool:
    return role in ROLES
