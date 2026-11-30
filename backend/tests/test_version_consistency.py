"""One version number for the whole product.

The API reports `app.version`, the frontend and desktop packages carry their own `version` field, and the
release workflow builds the installer from the desktop package. They have drifted before (API 1.0.1,
package.json 1.0.0), so this test fails as soon as one of them is bumped alone.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


def _package_version(relative: str) -> str:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))["version"]


def _api_version() -> str:
    source = (ROOT / "backend" / "app" / "main.py").read_text(encoding="utf-8")
    found = re.search(r'^app = FastAPI\(.*?\n\s*version="([^"]+)"', source, re.S | re.M)
    assert found, "could not find the FastAPI(version=...) line in backend/app/main.py"
    return found.group(1)


RC_SUFFIX = re.compile(r"-rc\d+$")


def test_every_component_reports_the_same_version():
    """Backend and frontend must match exactly. The desktop version may carry a `-rcN` suffix
    (X.Y.Z-rcN) so release candidates can be superseded by the final release; X.Y.Z must still match."""
    versions = {
        "backend/app/main.py": _api_version(),
        "frontend/package.json": _package_version("frontend/package.json"),
    }
    desktop = _package_version("desktop/package.json")
    for name, value in versions.items():
        assert SEMVER.match(value), f"{name} is not semver: {value!r}"
    assert len(set(versions.values())) == 1, f"version drift: {versions}"
    assert SEMVER.match(RC_SUFFIX.sub("", desktop)), f"desktop/package.json is not semver or X.Y.Z-rcN: {desktop!r}"
    assert RC_SUFFIX.sub("", desktop) == versions["backend/app/main.py"], (
        f"version drift: desktop {desktop!r} vs {versions}"
    )


def test_rc_suffix_only_allowed_on_desktop():
    assert RC_SUFFIX.sub("", "2.0.0-rc1") == "2.0.0"
    assert not SEMVER.match("2.0.0-rc1")


def test_version_matches_the_desktop_release_version():
    """Guards the release the team is shipping: the API version equals the desktop package version.
    The auto-release workflow bumps every version file together, so no literal is pinned here."""
    assert _api_version() == RC_SUFFIX.sub("", _package_version("desktop/package.json"))
