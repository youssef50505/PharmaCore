"""Reusable FastAPI access guards shared by routers of several modules (menu-page reads, branch ownership)."""
from fastapi import Depends

from app.core.database import get_db
from app.core.errors import ApiError
from app.core.permissions import permissions_for
from app.core.security import get_current_user, in_own_branch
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


def require_own_branch(user: User, branch_id) -> None:
    """Objects found by id carry their own branch; the router-level branch guard cannot see it."""
    if not in_own_branch(user, branch_id):
        raise ApiError(403, "branch_forbidden", "Permission denied. This belongs to another branch.")
