"""Characterization of the code/barcode helpers in `catalog/importing/normalize.py`.

These four lines were the ones no test reached: `code_text`'s float and non-text branches (159, 164, 167)
and `gtin_to_barcode`'s EAN-8 branch (217). They are pinned here before the barcode block moves to its own
module, so the move has something to be measured against.

They describe; they do not bless.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_codes_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'c.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.catalog.importing import normalize as N  # noqa: E402


class CodeTextCharacterization(unittest.TestCase):
    def test_none_and_bool_are_empty(self):
        self.assertEqual(N.code_text(None), "")
        self.assertEqual(N.code_text(True), "")
        self.assertEqual(N.code_text(False), "")

    def test_int_is_its_digits(self):
        self.assertEqual(N.code_text(6223000123456), "6223000123456")

    def test_an_excel_float_loses_its_trailing_zero(self):
        self.assertEqual(N.code_text(6223000123456.0), "6223000123456")

    def test_a_fractional_float_keeps_its_repr(self):
        self.assertEqual(N.code_text(1.5), repr(1.5))

    def test_nan_is_empty(self):
        self.assertEqual(N.code_text(float("nan")), "")

    def test_text_is_cleaned_and_digit_folded(self):
        self.assertEqual(N.code_text("  ١٢٣٤٥٦  "), "123456")


class GtinToBarcodeCharacterization(unittest.TestCase):
    def test_a_leading_zero_becomes_ean13(self):
        self.assertEqual(N.gtin_to_barcode("06223000123456"), "6223000123456")

    def test_six_leading_zeros_become_ean8(self):
        self.assertEqual(N.gtin_to_barcode("00000012345670"), "12345670")

    def test_no_leading_zero_stays_fourteen(self):
        self.assertEqual(N.gtin_to_barcode("16223000123456"), "16223000123456")


class GtinValidationCharacterization(unittest.TestCase):
    def test_a_generated_internal_barcode_is_a_valid_gtin(self):
        code = N.internal_barcode("probe-seed", 0)
        self.assertEqual(len(code), 13)
        self.assertTrue(N.is_valid_gtin(code))
        self.assertEqual(N.internal_barcode("probe-seed", 0), code)

    def test_effective_gtin_prefers_its_own_then_a_valid_barcode(self):
        self.assertEqual(N.effective_gtin("12345670", "6223000123456"), "12345670")
        self.assertEqual(N.effective_gtin("", N.internal_barcode("s")), N.to_gtin14(N.internal_barcode("s")))
        self.assertEqual(N.effective_gtin("", "not-a-code"), "")

    def test_scientific_notation_is_not_a_plausible_barcode(self):
        self.assertFalse(N.is_plausible_barcode("6.22E+12"))
        self.assertTrue(N.is_plausible_barcode("6223000123456"))


if __name__ == "__main__":
    unittest.main()
