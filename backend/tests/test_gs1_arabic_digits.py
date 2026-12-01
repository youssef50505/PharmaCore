"""GS1 parsing with Arabic-Indic digits.

A pharmacist can type or paste a scan with an Arabic keyboard. The parser must read it the
same as the ASCII scan, so Barcode Studio and the cashier find the medicine and show Western
digits in the codes."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.catalog.gs1 import parse_gs1_barcode  # noqa: E402

ASCII_PAREN = "(01)06221001000014(17)271231(10)LOT99(21)SN12345"
ARABIC_PAREN = "(٠١)٠٦٢٢١٠٠١٠٠٠٠١٤(١٧)٢٧١٢٣١(١٠)LOT٩٩(٢١)SN١٢٣٤٥"
ARABIC_RAW = "٠١٠٦٢٢١٠٠١٠٠٠٠١٤١٧٢٧١٢٣١١٠LOT٩٩\x1d٢١SN١٢٣٤٥"


class Gs1ArabicDigitTests(unittest.TestCase):
    def test_parenthesized_arabic_digits_parse_like_ascii(self):
        got = parse_gs1_barcode(ARABIC_PAREN)
        want = parse_gs1_barcode(ASCII_PAREN)
        self.assertTrue(got["is_gs1"])
        for key in ("gtin", "ean13", "expiry_date", "batch_number", "serial_number"):
            self.assertEqual(got[key], want[key], key)
        self.assertEqual(got["ean13"], "6221001000014")

    def test_raw_stream_arabic_digits_parse(self):
        got = parse_gs1_barcode(ARABIC_RAW)
        self.assertTrue(got["is_gs1"])
        self.assertEqual(got["gtin"], "06221001000014")
        self.assertEqual(got["expiry_date"], "2027-12-31")
        self.assertEqual(got["serial_number"], "SN12345")

    def test_plain_ean13_in_arabic_digits_comes_back_western(self):
        got = parse_gs1_barcode("٦٢٢١٠٠١٠٠٠٠١٤")
        self.assertFalse(got["is_gs1"])
        self.assertEqual(got["ean13"], "6221001000014")


if __name__ == "__main__":
    unittest.main()
