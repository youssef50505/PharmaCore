"""Offline behavior: a pharmacy PC may have no internet, so the built app must not depend on
any external network resource. The UI fonts (Cairo for Arabic, Plus Jakarta Sans) must ship
with the bundle, not stream from fonts.googleapis.com at page load."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INDEX = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
PKG = (ROOT / "frontend" / "package.json").read_text(encoding="utf-8")
ENTRY_CSS = (ROOT / "frontend" / "src" / "index.css")
ENTRY_TS = (ROOT / "frontend" / "src" / "main.tsx")


class OfflineFrontend(unittest.TestCase):
    def test_no_external_runtime_resources_in_index_html(self):
        # every external <link>/<script src> is a startup dependency on someone else's network
        external = re.findall(r'(?:href|src)="(https?://[^"]+)"', INDEX)
        self.assertEqual(external, [], f"index.html depends on external resources (breaks offline): {external}")

    def test_fonts_are_bundled(self):
        # the Cairo/Plus Jakarta Sans faces the design uses must come from an installed package
        self.assertIn("@fontsource/cairo", PKG, "Cairo (Arabic UI font) must be bundled, not from Google Fonts")
        css = ENTRY_CSS.read_text(encoding="utf-8") if ENTRY_CSS.exists() else ""
        ts = ENTRY_TS.read_text(encoding="utf-8") if ENTRY_TS.exists() else ""
        self.assertIn("@fontsource/cairo", css + ts, "the Cairo font package must be imported by the app entry")


if __name__ == "__main__":
    unittest.main()
