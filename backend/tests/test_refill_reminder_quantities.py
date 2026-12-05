"""The refill reminder names the medicine but never how much of it.

A patient (or the pharmacist reading the text before sending) gets «أموكسيل» with no pack, so the
order cannot be prepared from the message. The radar already carries each line's quantity and unit
(`last_medicines`), so the reminder must say «علبتين», «٥ علب», «١٢ قرص» - the same counted-noun
forms the rest of the app uses, in Arabic-Indic digits, never an ASCII digit.
"""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refillqty_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refillqty.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.inventory.shortage_service import _refill_reminder_message  # noqa: E402

CUSTOMER = SimpleNamespace(name_ar="مريض دوري", name_en="Refill Patient", next_refill_date=date(2026, 12, 18))


def message(medicines, today=date(2026, 12, 15)):
    return _refill_reminder_message(CUSTOMER, medicines, today)


def line(name, quantity, unit="box"):
    return {"medicine_name_ar": name, "medicine_name_en": "", "quantity": quantity, "unit": unit}


class RefillReminderQuantityTests(unittest.TestCase):
    def assertNoAsciiDigits(self, text):
        self.assertFalse([c for c in text if c in "0123456789"], text)

    def test_two_boxes_reads_as_duel_not_the_numeral(self):
        text = message([line("أموكسيل", 2)])
        self.assertIn("علبتين", text)
        self.assertNotIn("٢ علب", text)
        self.assertNoAsciiDigits(text)

    def test_five_boxes_carries_the_count_in_arabic_digits(self):
        text = message([line("أموكسيل", 5)])
        self.assertIn("٥ علب", text)
        self.assertNoAsciiDigits(text)

    def test_one_box_drops_the_numeral(self):
        text = message([line("أموكسيل", 1)])
        self.assertIn("علبة", text)
        self.assertNotIn("١ علبة", text)
        self.assertNoAsciiDigits(text)

    def test_twelve_tablets_uses_the_tablet_noun(self):
        text = message([line("أموكسيل", 12, "tablet")])
        self.assertIn("١٢ قرص", text)
        self.assertNoAsciiDigits(text)

    def test_each_named_medicine_carries_its_own_pack(self):
        text = message([line("أموكسيل", 2), line("كونجستال", 3)])
        self.assertIn("علبتين", text)
        self.assertIn("٣ علب", text)
        self.assertNoAsciiDigits(text)

    def test_a_line_without_a_quantity_still_names_the_medicine(self):
        text = message([{"medicine_name_ar": "أموكسيل", "medicine_name_en": ""}])
        self.assertIn("أموكسيل", text)
        self.assertNoAsciiDigits(text)


if __name__ == "__main__":
    unittest.main()
