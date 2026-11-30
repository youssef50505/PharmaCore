"""Stock errors from ringing up a sale come back in Arabic when the caller asks for Arabic."""
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.i18n import translate_detail  # noqa: E402


class SaleStockErrorsAr(unittest.TestCase):
    def test_translated(self):
        cases = [
            "Panadol Extra: only 42 tablets in stock for this invoice (boxes + strips + tablets together).",
            "Panadol Extra: Insufficient non-expired stock (requested 9, available 3). Expired batches are blocked.",
            "Panadol Extra: Insufficient non-expired stock (requested 30 tablets, available 12). Expired batches are blocked.",
            "Panadol Extra: This medicine is not sold by tablet.",
            "Panadol Extra: This medicine is not sold by strip.",
            "Panadol Extra: Unknown unit.",
            "Medicine #12 not found.",
            "Concurrent stock change detected: insufficient non-expired batch quantity.",
        ]
        for c in cases:
            ar = translate_detail(c)
            self.assertNotEqual(ar, c, c)
            self.assertTrue(any("؀" <= ch <= "ۿ" for ch in ar), ar)
        self.assertIn("Panadol Extra", translate_detail(cases[0]))
        self.assertIn("42", translate_detail(cases[0]))
        self.assertIn("12", translate_detail(cases[2]))


if __name__ == "__main__":
    unittest.main()
