"""One caption for the QR, in one place, in both papers (#1826).

The Arabic caption under the receipt QR existed in three copies: the backend constant the voucher and the A4 PDF
print, and two literals in the POS page. Two of them said "إيصال إلكتروني — ETA" - Arabic set in a Latin word - and a
change to one left the paper printing the other. This test holds them to one string.
"""
import re
from pathlib import Path

from app.shared.pdf import RECEIPT_QR_CAPTION, receipt_qr_caption

PAGE = Path(__file__).resolve().parents[2] / "frontend/src/modules/pos/pages/POSPage.tsx"
ARABIC = re.compile(r"[\u0600-\u06FF]")
LATIN = re.compile(r"[A-Za-z]")

# The 58mm roll is the narrowest paper the caption prints on, and that line does not wrap: the thermal sheet is
# 219.2px of body at 96dpi and the caption sits at 10px. Measured 2026-12-07 through buildThermalReceiptDocument on
# f469b6a9: 30 characters ink 90.7px, 70 ink 198.3px, 76 ink 213.4px and still fit, 80 ink 224.3px and run 5.1px
# past the paper edge, cut on both sides. The line leaves the sheet at about 78 characters, so 70 keeps 10.5px of
# slack. The 80mm roll holds about 110, so 58mm sets the bound.
MAX_CAPTION_CHARS_58MM = 70


def test_the_arabic_caption_is_arabic():
    caption = RECEIPT_QR_CAPTION["ar"]
    assert ARABIC.search(caption), caption
    assert not LATIN.search(caption), f"the Arabic caption carries Latin letters: {caption!r}"


def test_the_english_caption_is_english():
    assert RECEIPT_QR_CAPTION["en"] == "E-invoice — ETA"
    assert receipt_qr_caption("en") == RECEIPT_QR_CAPTION["en"]
    assert receipt_qr_caption("ar") == RECEIPT_QR_CAPTION["ar"]
    assert receipt_qr_caption("") == RECEIPT_QR_CAPTION["en"]


def test_the_till_prints_the_same_caption_the_papers_print():
    source = PAGE.read_text(encoding="utf-8")
    assert "إيصال إلكتروني — ETA" not in source, "a second Arabic caption is left in the POS page"
    picks = re.findall(r"pick\('E-invoice — ETA',\s*'([^']*)'\)", source)
    assert picks, "the POS page no longer carries the caption fallback at all"
    assert set(picks) == {RECEIPT_QR_CAPTION["ar"]}, picks


def test_the_qr_caption_fits_the_58mm_line():
    """The caption is one nowrap line on the 58mm slip, so its length is a printing limit, not a style choice.

    A caption that grows past the sheet is cut off at the pharmacy counter and nobody sees it until a customer is
    handed the paper, so the length is held here rather than measured by hand on the next edit.
    """
    for lang in ("ar", "en"):
        caption = RECEIPT_QR_CAPTION[lang]
        assert len(caption) <= MAX_CAPTION_CHARS_58MM, (
            f"the {lang} caption is {len(caption)} characters; at 58mm the line holds 76 "
            f"(213.4px of 219.2) and 80 overflow the paper edge (224.3px): {caption!r}"
        )
