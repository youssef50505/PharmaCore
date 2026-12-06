"""The pack refusal answers Arabic even for a pack error its map has never seen.

`_pack_refusal` builds the counter's refusal when a medicine cannot be sold in the unit the till asked for. Its map
covers the errors the pack rules raise today; the fallback is the branch for one it does not know, and it used to
answer in English alone (`"Panadol: <the exception>"`). A fallback is by definition the branch nobody expected to
hit, so it is written in the counter's language too: the medicine's name in Arabic, what to check, and the server's
own words after it - rather than a claim that it cannot be reached, which expires the day someone adds a pack error.

Also holds every sentence in the map to Arabic, so a new pack rule cannot ship an English line under an Arabic till.
"""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_packfb_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'packfb.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.pos import sales_service  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")


class _Med:
    name_en = "Panadol"
    name_ar = "بانادول"


class _MedWithoutArabic:
    name_en = "Panadol"
    name_ar = ""


class PackRefusalFallback(unittest.TestCase):
    def test_a_pack_error_the_map_does_not_know_still_answers_arabic(self):
        detail = sales_service._pack_refusal(_Med(), ValueError("This pack cannot be split that way."))
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the fallback answered: {detail}")
        self.assertIn("بانادول", detail, f"the fallback has to name the medicine in Arabic: {detail}")
        self.assertIn("This pack cannot be split that way.", detail,
                      f"the server's own words are kept for an English client and the logs: {detail}")

    def test_a_medicine_with_no_arabic_name_falls_back_to_its_english_one(self):
        detail = sales_service._pack_refusal(_MedWithoutArabic(), ValueError("This pack cannot be split that way."))
        self.assertTrue(ARABIC.search(detail), f"the sentence is Arabic even when the name is not: {detail}")
        self.assertIn("Panadol", detail, f"the medicine is still named: {detail}")

    def test_every_known_pack_error_answers_arabic(self):
        for error, sentence in sales_service._PACK_REFUSAL_AR.items():
            self.assertTrue(ARABIC.search(sentence), f"the map entry for {error!r} is not Arabic: {sentence}")


if __name__ == "__main__":
    unittest.main()
