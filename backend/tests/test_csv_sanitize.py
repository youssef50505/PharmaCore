"""CSV formula-injection guard: neutralise formulas but leave plain numbers (e.g. -50.00) untouched.
OWASP: prefix a cell with a single quote when it starts with = + - @ TAB CR and is not a plain number."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(tempfile.mkdtemp()) / 't.db'}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.services import sanitize_csv_cell  # noqa: E402


class SanitizeCsvCellTests(unittest.TestCase):
    def test_plain_numbers_stay_numbers(self):
        for v in ("-50.00", "+12", "-0.5", "-1,250.00".replace(",", ""), 7, -3, 2.5, -2.5):
            self.assertEqual(sanitize_csv_cell(v), str(v), v)

    def test_formulas_are_neutralised(self):
        for v in ("=1+1", "+1+1", "-1+1", "@SUM(A1)", "-2+3*cmd|' /C calc'!A0", "=HYPERLINK(\"http://x\")", "\t=1", "\r=1", "-", "+", "--5"):
            self.assertTrue(sanitize_csv_cell(v).startswith("'"), v)

    def test_normal_text_and_arabic_untouched(self):
        for v in ("باراسيتامول", "Panadol 500", "", None):
            self.assertEqual(sanitize_csv_cell(v), "" if v is None else v)


if __name__ == "__main__":
    unittest.main()
