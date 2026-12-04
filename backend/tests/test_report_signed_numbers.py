"""A signed number in a report stays a number in Excel.

The attendance export prints the rota difference with an explicit sign ("+5.69" when the employee worked more than the
rota, "-3.00" when less). Only the positive form carried a "+", and the cell-to-number conversion refused a leading plus,
so the same column was numeric for some employees and text for others: an owner who selected the column and summed it in
Excel silently lost every positive value.
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_signnum_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook  # noqa: E402

from app.shared.services import _as_number, build_excel_report  # noqa: E402


class SignedNumberTests(unittest.TestCase):
    def test_a_leading_plus_is_still_a_number(self):
        self.assertEqual(_as_number("+5.69"), 5.69)
        self.assertEqual(_as_number("-3.00"), -3.0)

    def test_codes_with_a_leading_zero_stay_text(self):
        self.assertEqual(_as_number("01001234567"), "01001234567")
        self.assertEqual(_as_number("+201001234567"), "+201001234567")

    def test_the_attendance_rota_difference_column_is_numeric_in_the_sheet(self):
        data = build_excel_report(
            "attendance", ["Employee", "Rota Diff (h)"],
            [["A", "+5.69"], ["B", "-3.00"], ["Total", "+2.69"]],
        )
        ws = load_workbook(io.BytesIO(data)).active
        self.assertEqual(ws["B2"].value, 5.69)
        self.assertEqual(ws["B3"].value, -3.0)
        self.assertEqual(ws["B4"].value, 2.69)


if __name__ == "__main__":
    unittest.main()
