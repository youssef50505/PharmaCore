"""Every HTTP endpoint must make a conscious authentication choice.

Walks the FastAPI route table: each route either reaches get_current_user through its dependency tree
(all guards - require_roles, require_page, require_capability, owner_only, export_guard_dependency,
require_purchase_access - wrap it) or is on the explicit public list below with a reason. A new
endpoint fails this test until its author picks one of the two, so an unauthenticated route cannot
slip in by accident.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.routing import APIRoute  # noqa: E402

from app.core.security import get_current_user, get_current_user_even_if_locked  # noqa: E402
from app.main import app  # noqa: E402

AUTH_FUNCS = {get_current_user, get_current_user_even_if_locked}


def _api_routes():
    """Every APIRoute the app serves. FastAPI's deferred include (_IncludedRouter) keeps the
    included APIRouter under original_router, and routers include routers; unwrap recursively."""
    out = []

    def walk(routes):
        for r in routes:
            if isinstance(r, APIRoute):
                out.append(r)
            elif type(r).__name__ == "_IncludedRouter":
                walk(r.original_router.routes)

    walk(app.routes)
    return out

# Endpoints that must answer without a session, with the reason each is safe.
PUBLIC = {
    ("GET", "/api/health"): "liveness probe; returns only a status flag",
    ("POST", "/api/auth/login"): "the login itself; rate-limited and timing-equalized",
    ("POST", "/api/auth/logout"): "takes the bearer token directly and revokes it; a dead token is a no-op",
    ("POST", "/api/sessions/unlock"): "lock screen: verifies the locked session's token plus password/PIN itself",
    ("GET", "/api/setup/state"): "first-run wizard asks whether setup is done; reveals only a boolean",
    ("POST", "/api/setup/bootstrap"): "first-run wizard; refuses once any user exists",
    ("GET", "/api/setup/backups"): "first-run restore lists local backups; refuses once any user exists",
    ("POST", "/api/setup/restore-upload"): "first-run restore upload; refuses once any user exists",
    ("POST", "/api/setup/restore/{filename}"): "first-run restore; typed confirmation, refuses once any user exists",
    ("GET", "/api/medicines/{medicine_id}/image"): "<img> tags send no auth header; serves public product images only",
    ("POST", "/api/diagnostics/inbox"): "support-drop receiver; 404 unless PHARMACORE_DIAGNOSTICS_INBOX_DIR is set, and then it only stores a fixed-shape bundle, reads nothing",
    ("POST", "/api/monitoring/client-event"): "page crash report; 204 and nothing at all unless error reporting is on, stores nothing, 16 KB cap, 30 a minute; open because the login screen can crash before a token exists",
}


def _calls(dependant, seen=None):
    seen = seen if seen is not None else set()
    for dep in dependant.dependencies:
        if id(dep) in seen:
            continue
        seen.add(id(dep))
        yield dep.call
        yield from _calls(dep, seen)


class EndpointAuthCoverageTests(unittest.TestCase):
    def test_every_endpoint_is_authenticated_or_explicitly_public(self):
        problems = []
        for route in _api_routes():
            for method in route.methods - {"HEAD", "OPTIONS"}:
                key = (method, route.path)
                calls = list(_calls(route.dependant))
                if any(c in AUTH_FUNCS for c in calls):
                    continue
                if key in PUBLIC:
                    continue
                problems.append(f"{method} {route.path} ({route.name})")
        self.assertEqual(problems, [], "endpoints with no auth dependency and no public-list entry:\n  " + "\n  ".join(problems))

    def test_public_list_matches_reality(self):
        # A stale entry confuses the next reader: every listed route must exist and stay unauthenticated.
        routes = _api_routes()
        have = {(m, r.path) for r in routes for m in r.methods - {"HEAD", "OPTIONS"}}
        for key, _reason in PUBLIC.items():
            with self.subTest(route=key):
                self.assertIn(key, have, f"{key} no longer exists; drop it from PUBLIC")
                route = next(r for r in routes if key[0] in r.methods and r.path == key[1])
                calls = list(_calls(route.dependant))
                self.assertFalse(any(c in AUTH_FUNCS for c in calls), f"{key} is authenticated now; drop it from PUBLIC")


if __name__ == "__main__":
    unittest.main()
