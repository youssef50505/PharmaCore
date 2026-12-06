"""A date column in an export is a real date, so the owner can sort by it (#1627 follow-up).

A sheet sorted by a day/month/year string puts 01/12/2026 before 30/11/2026, which is wrong in a way the owner only
notices after he has trusted the sort. The cell is a date value formatted day/month/year: it sorts as a date, filters
as a date, and still reads the way the rest of the paper reads. A text column stays text.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_xlsxdate_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'xlsxdate.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook  # noqa: E402

from app.shared.services import build_excel_report  # noqa: E402


def _sheet(rows):
    data = build_excel_report("تقرير", ["التاريخ", "الفاتورة", "الإجمالي (ج.م)"], rows, lang="ar",
                              money_cols=[2], text_cols=[1])
    return load_workbook(io.BytesIO(data)).active


class XlsxDateCellTests(unittest.TestCase):
    def test_a_date_cell_is_a_date_and_sorts_like_one(self):
        ws = _sheet([["2026-12-01", "INV-2026-0002", "10.00"], ["2026-11-30", "INV-2026-0001", "20.00"]])
        first, second = ws["A2"].value, ws["A3"].value
        self.assertIsInstance(first, datetime)
        self.assertIsInstance(second, datetime)
        self.assertEqual(ws["A2"].number_format, "dd/mm/yyyy", "it reads day/month/year like the rest of the paper")
        # the point of the change: as dates they sort 30/11 before 01/12, while the strings they replace do not
        self.assertEqual([d.day for d in sorted([first, second])], [30, 1])
        self.assertLess("01/12/2026", "30/11/2026", "as text December sorts before November, which is the defect")

    def test_a_stamp_cell_keeps_its_clock_and_reads_day_month_year(self):
        ws = _sheet([["2026-12-06 17:12", "INV-2026-0003", "5.00"]])
        self.assertEqual(ws["A2"].value, datetime(2026, 12, 6, 17, 12))
        self.assertEqual(ws["A2"].number_format, "dd/mm/yyyy hh:mm")

    def test_a_code_column_stays_text(self):
        ws = _sheet([["2026-12-06", "INV-2026-1060", "5.00"]])
        self.assertEqual(ws["B2"].value, "INV-2026-1060", "an invoice number stays exactly as stored")
        self.assertIsInstance(ws["A2"].value, datetime, "the date column is declared text too, and is still a date")


if __name__ == "__main__":
    unittest.main()
