"""One version number, in one place.

The release gate refuses a till that talks to a server of a different build, and it can only be honest if the number
the server reports is the number the bundle was built with. That is `frontend/package.json` - read at runtime by
backend/app/core/version.py - with `PINNED` as the copy a packaged sidecar reports. This test is what stops the two
from drifting: move one and it fails.
"""
import json
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("PHARMACORE_DEMO_DATA", "1")
_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core import version as version_mod  # noqa: E402
from app.core.version import PINNED, app_version  # noqa: E402
from app.main import app  # noqa: E402

FRONTEND_PKG = _BACKEND.parent / "frontend" / "package.json"


class OneVersionNumberTests(unittest.TestCase):
    def test_the_server_reports_the_bundle_version(self):
        self.assertEqual(app_version(), json.loads(FRONTEND_PKG.read_text(encoding="utf-8"))["version"])

    def test_the_app_serves_that_number(self):
        self.assertEqual(app.version, app_version())
        self.assertEqual(app.version, json.loads(FRONTEND_PKG.read_text(encoding="utf-8"))["version"])

    def test_the_packaged_fallback_matches_the_bundle_too(self):
        # a sidecar has no frontend tree beside it, so it reports PINNED: the same number, or the gate would refuse
        # a packaged terminal against its own server
        self.assertEqual(PINNED, json.loads(FRONTEND_PKG.read_text(encoding="utf-8"))["version"])

    def test_the_fallback_is_what_a_packaged_sidecar_uses(self):
        original = version_mod._FRONTEND_PKG
        try:
            version_mod._FRONTEND_PKG = Path("/nonexistent/package.json")
            self.assertEqual(app_version(), PINNED)
        finally:
            version_mod._FRONTEND_PKG = original


if __name__ == "__main__":
    unittest.main()
