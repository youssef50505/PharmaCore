"""GS1 regexes are ASCII-strict: only [0-9] parses, never other Unicode decimal digits.

Python's \\d matches Arabic-Indic, Devanagari and other Unicode digits, so a code in a script the
digit normalizer does not cover used to parse as is_gs1:true with a garbage GTIN. The parser now
matches [0-9] only, like the TypeScript parser; Arabic-Indic and Persian input still parses because
parse_gs1_barcode normalizes those to ASCII first (test_gs1_arabic_indic_digits.py)."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from app.modules.catalog.gs1 import parse_gs1_barcode  # noqa: E402

# Devanagari digits: \d matches them, [0-9] does not, and normalize_digits does not map them.
DEVANAGARI_STREAM = "(०१)०९९९०००१००००१७(१७)२६१२३१(१०)B1"


class Gs1AsciiStrictDigitTests(unittest.TestCase):
    def test_unicode_gtin_digits_do_not_leak_into_the_gtin(self):
        # ASCII AI, Devanagari value: \d accepts it and returns a garbage Unicode-digit GTIN; [0-9] rejects it.
        parsed = parse_gs1_barcode("(01)०६२२१००१००००१४(17)261231(10)B1")
        self.assertEqual(parsed["gtin"], "")
        self.assertEqual(parsed["ean13"], "")

    def test_non_normalized_unicode_ai_does_not_parse_as_gs1(self):
        parsed = parse_gs1_barcode(DEVANAGARI_STREAM)
        self.assertFalse(parsed["is_gs1"])
        self.assertEqual(parsed["gtin"], "")
        self.assertEqual(parsed["raw"], DEVANAGARI_STREAM)

    def test_unicode_expiry_digits_yield_no_expiry(self):
        parsed = parse_gs1_barcode("(01)06221001000014(17)२६१२३१(10)B1")
        self.assertTrue(parsed["is_gs1"])  # the ASCII (01) still parses
        self.assertEqual(parsed["gtin"], "06221001000014")
        self.assertIsNone(parsed["expiry_date"])
        self.assertFalse(parsed["is_expired"])

    def test_ascii_gs1_still_parses(self):
        parsed = parse_gs1_barcode("(01)06221001000014(17)261231(10)B1")
        self.assertTrue(parsed["is_gs1"])
        self.assertEqual(parsed["gtin"], "06221001000014")
        self.assertEqual(parsed["ean13"], "6221001000014")
        self.assertEqual(parsed["expiry_date"], "2026-12-31")
        self.assertEqual(parsed["batch_number"], "B1")
