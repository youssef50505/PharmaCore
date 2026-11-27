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


def test_every_component_reports_the_same_version():
    versions = {
        "backend/app/main.py": _api_version(),
        "frontend/package.json": _package_version("frontend/package.json"),
        "desktop/package.json": _package_version("desktop/package.json"),
    }
    assert len(set(versions.values())) == 1, f"version drift: {versions}"
    for name, value in versions.items():
        assert SEMVER.match(value), f"{name} is not semver: {value!r}"


def test_version_is_2_0_0():
    """Guards the release the team is shipping; bump this together with the three files above."""
    assert _api_version() == "2.0.0"
