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
