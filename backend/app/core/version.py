"""The one version number: the frontend bundle's package.json.

The release gate compares the server's build to the bundle's, so the server has to report the number the bundle is
built with. A second literal that happens to match today is a number that will drift the first time somebody bumps
one and not the other, and the gate would then pass while the two builds differ.

A packaged sidecar has no frontend tree beside it, so it reports the number baked into the release (`PINNED`).
tests/test_version_single_source.py holds PINNED and package.json equal, and fails the moment one moves alone.
"""
import json
from pathlib import Path

PINNED = "2.0.10"
_FRONTEND_PKG = Path(__file__).resolve().parents[3] / "frontend" / "package.json"


def app_version() -> str:
    try:
        return str(json.loads(_FRONTEND_PKG.read_text(encoding="utf-8"))["version"])
    except Exception:
        # packaged sidecar: the frontend tree is not shipped beside the backend
        return PINNED
