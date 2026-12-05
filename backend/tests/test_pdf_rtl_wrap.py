"""Arabic PDF cells that wrap keep their reading order: first words on the first line (the old code wrapped the already
reversed text, so "الفرع الرئيسي - مدينة نصر" printed "الرئيسي - مدينة نصر" above "الفرع")."""
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reportlab.lib.styles import ParagraphStyle  # noqa: E402

from app.shared.services import RtlParagraph, _register_fonts, build_pdf_report, shape_ar, wrap_logical  # noqa: E402

TEXT = "الفرع الرئيسي - مدينة نصر"


class PdfRtlWrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        assert _register_fonts(), "bundled Arabic font must load"

    def test_lines_are_cut_in_reading_order(self):
        lines = wrap_logical(TEXT, 60, "PCSans", 8.5)
        self.assertGreater(len(lines), 1)
        self.assertEqual(" ".join(lines), TEXT)
        self.assertTrue(lines[0].startswith("الفرع"))
        self.assertTrue(lines[-1].endswith("نصر"))

    def test_wide_cell_stays_on_one_line_and_long_word_never_loops(self):
        self.assertEqual(wrap_logical(TEXT, 1000, "PCSans", 8.5), [TEXT])
        self.assertEqual(wrap_logical("كلمةطويلةجدا", 5, "PCSans", 8.5), ["كلمةطويلةجدا"])
        self.assertEqual(wrap_logical("", 50, "PCSans", 8.5), [""])

    def test_paragraph_puts_the_first_words_on_the_first_line(self):
        style = ParagraphStyle("c", fontName="PCSans", fontSize=8.5, leading=11)
        p = RtlParagraph(TEXT, style)
        w, h = p.wrap(60, 500)
        self.assertGreater(h, 11 * 1.5, "narrow cell should wrap")
        first_line = wrap_logical(TEXT, 60, "PCSans", 8.5)[0]
        self.assertTrue(p.getPlainText().startswith(shape_ar(first_line)))

    def test_pdf_with_wrapping_arabic_and_latin_cells_builds(self):
        pdf = build_pdf_report("فارما كور: تقرير", "تاريخ الإصدار: 2026-12-01 13:39",
                               ["التاريخ", "الفرع", "الوصف"],
                               [["2026-12-01", TEXT * 3, "Main Branch Monthly Rent"], ["", "", ""]], lang="ar")
        self.assertTrue(pdf.startswith(b"%PDF"))
        en = build_pdf_report("Report", "Generated", ["Date", "Branch"], [["2026-12-01", "Main Branch"]], lang="en")
        self.assertTrue(en.startswith(b"%PDF"))

    def test_arabic_cell_in_an_english_report_is_shaped(self):
        # Receipts and several exports are built with lang="en", but a medicine or pharmacy name can still be
        # Arabic. Unshaped Arabic prints as disconnected letters in reverse order, so the cell must go through
        # RtlParagraph whatever the report language.
        import app.shared.pdf as pdf_mod
        import app.shared.services as svc
        seen = []
        orig = pdf_mod.RtlParagraph

        class Probe(orig):
            def __init__(self, text, style, esc=lambda t: t):
                seen.append(text)
                super().__init__(text, style, esc)

        pdf_mod.RtlParagraph = Probe
        try:
            pdf = svc.build_pdf_report("Sales Receipt", "Invoice: INV-1", ["Medicine", "Qty"],
                                       [["بنادول اكسترا", "2"]], lang="en")
        finally:
            pdf_mod.RtlParagraph = orig
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertEqual(seen, ["بنادول اكسترا"],
                         "an Arabic cell in an English report must be shaped, not printed as raw logical text")


if __name__ == "__main__":
    unittest.main()
