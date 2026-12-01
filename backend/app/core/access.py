"""Reusable FastAPI access guards shared by routers of several modules (menu-page reads, branch ownership)."""
from typing import Iterable

from fastapi import Depends, Request

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.permissions import permissions_for
from app.core.security import get_current_user, in_own_branch, log_denied, require_roles
from app.models import User
from app.shared.services import get_settings_dict


def require_page(page: str):
    """Read guard: the caller's role (plus the owner's per-employee overrides) must own this menu page.
    Stock cost, expiry value and supplier money sit behind these pages; delivery and assistants have none of them."""

    def checker(db=Depends(get_db), current_user: User = Depends(get_current_user)) -> User:
        if page not in permissions_for(current_user, get_settings_dict(db))["pages"]:
            raise ApiError(403, "page_forbidden", f"Permission denied. No access to the {page} page.")
        return current_user

    return checker


def require_page_roles(page: str, roles: Iterable[str]):
    """Action guard: the role gate plus the menu page the action belongs to.

    The owner can grant or take away a page per employee. Without the page half, denying the page
    hid the menu entry but left the role-gated API behind it open, so the deny did not hold.
    The role check runs first, so the audit row and the message still name the role.
    """

    role_guard = require_roles(roles)

    def checker(request: Request, db=Depends(get_db), current_user: User = Depends(role_guard)) -> User:
        if page not in permissions_for(current_user, get_settings_dict(db))["pages"]:
            log_denied(current_user, request, f"page {page}")
            raise ApiError(403, "page_forbidden", f"Permission denied. No access to the {page} page.")
        return current_user

    return checker


def require_own_branch(user: User, branch_id) -> None:
    """Objects found by id carry their own branch; the router-level branch guard cannot see it."""
    if not in_own_branch(user, branch_id):
        raise ApiError(403, "branch_forbidden", "Permission denied. This belongs to another branch.")
