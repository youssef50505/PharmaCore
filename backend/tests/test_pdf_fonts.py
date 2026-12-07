"""The Arabic font is part of the install, and a missing one fails loudly.

`pdf._register_fonts` used to return False when the two TTF files did not load, and every caller quietly switched to
Helvetica. Helvetica has no Arabic glyphs, so the failure mode was an Arabic receipt full of empty boxes, a 200
response and an empty log. These tests hold both halves of the fix: the files are in the tree and load through
TTFont, and a font that cannot be loaded raises instead of handing back a quiet False.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reportlab.pdfbase import pdfmetrics  # noqa: E402
from reportlab.pdfbase.ttfonts import TTFont  # noqa: E402

from app.shared import pdf  # noqa: E402
from app.shared.pdf import FontUnavailable, _register_fonts  # noqa: E402

FONT_DIR = Path(pdf.__file__).resolve().parent / "fonts"
FONTS = ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")


class BundledFontTests(unittest.TestCase):
    def setUp(self):
        self._font_dir, self._ready = pdf._FONT_DIR, pdf._FONT_READY

    def tearDown(self):
        pdf._FONT_DIR, pdf._FONT_READY = self._font_dir, self._ready

    def test_both_font_files_are_in_the_tree_and_load(self):
        for name in FONTS:
            path = FONT_DIR / name
            self.assertTrue(path.is_file(), f"{name} is missing from {FONT_DIR}")
            self.assertGreater(path.stat().st_size, 100_000, f"{name} is a stub: {path.stat().st_size} bytes")
            face = TTFont(name, str(path))
            self.assertTrue(face.face.name, f"{name} parsed without a font name")

    def test_the_font_registers_and_draws_arabic(self):
        self.assertIs(_register_fonts(), True)
        # A width of 0 would mean the glyphs are missing from the face even though the file loaded.
        self.assertGreater(pdfmetrics.getFont("PCSans").stringWidth("صنف", 10), 0)

    def test_a_missing_font_raises_instead_of_falling_back_to_helvetica(self):
        with tempfile.TemporaryDirectory() as empty:
            pdf._FONT_DIR, pdf._FONT_READY = Path(empty), None
            with self.assertRaises(FontUnavailable) as caught:
                _register_fonts()
            message = str(caught.exception)
            self.assertIn("DejaVuSans.ttf", message)
            self.assertIn(empty, message)

    def test_a_corrupt_font_raises_and_is_not_remembered_as_loaded(self):
        with tempfile.TemporaryDirectory() as broken:
            (Path(broken) / "DejaVuSans.ttf").write_bytes(b"not a font")
            pdf._FONT_DIR, pdf._FONT_READY = Path(broken), None
            with self.assertRaises(FontUnavailable):
                _register_fonts()
            # Still unset, so a later call in the same process retries instead of believing the fonts are fine.
            self.assertIsNone(pdf._FONT_READY)


if __name__ == "__main__":
    unittest.main()
