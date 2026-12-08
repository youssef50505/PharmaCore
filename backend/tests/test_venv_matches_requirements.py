"""The venv carries every package the repo declares, so a stale venv never reads as a broken repo.

Two files went red on a venv built before `sentry-sdk` and `zxing-cpp` were added: they failed at import, and the
suite looked broken while the repo was fine. This checks the declared distributions by their distribution name -
what the requirements files list - not by import name, so `zxing-cpp` and `sentry-sdk` are checked as written.
"""
import re
import unittest
from importlib import metadata
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[^\]]*\])?\s*([=<>!~]=?.*)?$")


def declared(path: Path) -> list:
    """The distribution names one requirements file declares, in order, without duplicates."""
    out = []
    for line in path.read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        # -r/-c/--options are not packages; a ";" marker means the package is for another interpreter or platform
        if not line or line.startswith("-") or ";" in line:
            continue
        m = _NAME.match(line)
        if m and m.group(1).lower() not in [n.lower() for n in out]:
            out.append(m.group(1))
    return out


class VenvMatchesRequirementsTests(unittest.TestCase):
    def test_every_declared_distribution_is_installed(self):
        missing = []
        for name in ("requirements.txt", "requirements-dev.txt"):
            path = BACKEND / name
            if path.exists():
                missing += [d for d in declared(path) if not self._installed(d)]
        self.assertEqual(missing, [], "the venv is missing packages the repo declares: " + ", ".join(missing)
                         + " - run: pip install -r requirements.txt -r requirements-dev.txt")

    @staticmethod
    def _installed(dist: str) -> bool:
        try:
            metadata.version(dist)
            return True
        except metadata.PackageNotFoundError:
            return False
