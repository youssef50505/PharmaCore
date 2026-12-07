"""A figure sits under its own header.

The receipt and every report share one table builder. When a column's cells are figures and its header is set from the
other end, the header stops short of the numbers and the empty band left at the edge of the table reads as a column
with nothing in it. The header of a figure column is set from the same end as the figures: the right in English, the
left in Arabic.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from app.shared.pdf import build_pdf_report

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_align_"))

WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>')


def _lines(pdf_bytes, name):
    pdf = TMP / name
    pdf.write_bytes(pdf_bytes)
    out = subprocess.run(["pdftotext", "-bbox", "-f", "1", "-l", "1", str(pdf), "-"],
                         capture_output=True, text=True).stdout
    lines = {}
    for xmin, ymin, xmax, ymax, text in WORD.findall(out):
        lines.setdefault(round(float(ymin)), []).append((float(xmin), float(xmax), text))
    return {y: sorted(words) for y, words in lines.items()}


def _word(lines, text):
    for y, words in lines.items():
        for xmin, xmax, word in words:
            if word == text:
                return xmin, xmax
    raise AssertionError(f"{text!r} not printed; got {[(w[2], w[0]) for ws in lines.values() for w in ws]}")


class FiguresAlignWithTheirHeadersTests(unittest.TestCase):
    def _report(self, lang, headers, rows, name):
        return _lines(build_pdf_report("Statement", "customer", headers, rows, lang=lang), name)

    def test_a_figure_header_is_set_from_the_same_end_as_the_figures(self):
        lines = self._report("en", ["Medicine", "Qty", "Total (EGP)"],
                             [["Panadol Extra", "3", "204.00"], ["Augmentin 1g", "1", "165.00"]], "en.pdf")
        # the right edge is what a right-aligned figure and its header share
        self.assertAlmostEqual(_word(lines, "Qty")[1], _word(lines, "3")[1], delta=1.5)
        self.assertAlmostEqual(_word(lines, "(EGP)")[1], _word(lines, "204.00")[1], delta=1.5)

    def test_a_word_column_keeps_its_alignment(self):
        lines = self._report("en", ["Medicine", "Qty"], [["Panadol Extra", "3"]], "en_words.pdf")
        self.assertAlmostEqual(_word(lines, "Medicine")[0], _word(lines, "Panadol")[0], delta=1.5)

    def test_the_same_rule_mirrors_in_arabic(self):
        # the end of the Arabic line is the left, so a figure and its header are set from the left there
        lines = self._report("ar", ["Item", "Qty", "Total"], [["Panadol", "3", "204.00"]], "ar.pdf")
        self.assertAlmostEqual(_word(lines, "Qty")[0], _word(lines, "3")[0], delta=1.5)
        self.assertAlmostEqual(_word(lines, "Total")[0], _word(lines, "204.00")[0], delta=1.5)


if __name__ == "__main__":
    unittest.main()
