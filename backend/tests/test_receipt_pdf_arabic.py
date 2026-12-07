"""The Arabic receipt must give its Arabic back when the text is read out of the PDF.

The shaper hands reportlab Arabic Presentation Forms-B (U+FE70..U+FEFF) and the lam-alef ligatures, and reportlab
writes the PDF's ToUnicode map straight from those codes. The page then looks right and reads as garbage: a copy
from the receipt, a screen reader, or anything that extracts the text gets U+FEFB and friends instead of "لا", and
plain Arabic never appears at all. These tests read the ToUnicode map out of the built PDF, which is what every
extractor uses.
"""
import re
import zlib

from app.shared.pdf import build_pdf_report

ARABIC_ROWS = [
    ["بنادول اكسترا ٢٤ قرص", "B2610-M1", "١ علبة", "٦٨٫٠٠", "٦٨٫٠٠"],
    ["فيتامين د ٥٠٠٠٥ وحدة", "B9981-A2", "٢ علبة", "١٢٣٫٤٥", "٢٤٦٫٩٠"],
]
ARABIC_HEADERS = ["الصنف", "التشغيلة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"]


def _receipt(lang: str = "ar") -> bytes:
    return build_pdf_report(
        "فارما كور — إيصال بيع",
        "فاتورة INV-2026-1062 | العميل: حسن الشاذلي | آجل",
        ARABIC_HEADERS,
        ARABIC_ROWS,
        lang=lang,
    )


def _cmap_destinations(pdf: bytes) -> list[str]:
    """Every text string the PDF's ToUnicode maps point at, in the order the maps list them."""
    found: list[str] = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf, re.S):
        raw = match.group(1)
        try:
            body = zlib.decompress(raw).decode("latin-1")
        except zlib.error:
            continue
        if "beginbfchar" not in body:
            continue
        for block in re.findall(r"beginbfchar(.*?)endbfchar", body, re.S):
            for _src, dst in re.findall(r"<([0-9A-Fa-f]{2})>\s*<([0-9A-Fa-f]+)>", block):
                units = bytes.fromhex(dst)
                found.append(units.decode("utf-16-be", errors="replace"))
    return found


def test_the_arabic_receipt_maps_its_text_back_to_arabic_letters():
    """No character a reader gets back may sit in the presentation-form block."""
    destinations = _cmap_destinations(_receipt())
    assert destinations, "the receipt carries no ToUnicode map at all"
    shaped = [
        ch
        for text in destinations
        for ch in text
        if "\ufe70" <= ch <= "\ufeff" or "\ufb50" <= ch <= "\ufdff"
    ]
    assert not shaped, f"{len(shaped)} characters come back as Arabic presentation forms, e.g. {shaped[:5]!r}"


def test_a_word_typed_on_the_receipt_comes_back_as_that_word():
    """The letters of "إيصال" and "الصنف" have to be in the map as typed, not as their joined glyphs."""
    joined = "".join(_cmap_destinations(_receipt()))
    for word in ("إيصال", "الصنف", "بنادول"):
        missing = [ch for ch in word if ch not in joined]
        assert not missing, f"the receipt's map never yields {word!r}; missing {missing!r}"


def test_the_lam_alef_ligature_comes_back_as_two_letters():
    """The ligature is drawn as one glyph; a reader must still get "لا" out of it."""
    joined = "".join(_cmap_destinations(_receipt()))
    assert "لا" in joined, "the lam-alef ligature is not mapped back to its two letters"


def test_the_english_receipt_keeps_its_plain_latin_map():
    """The English paper must not change: its text already comes back as typed."""
    pdf = build_pdf_report(
        "PharmaCore — Sales Receipt",
        "Invoice: INV-2026-1062 | Date: 2026-12-07 14:03 | Payment: Cash | Status: COMPLETED",
        ["Medicine", "Batch", "Qty", "Price (EGP)", "Total (EGP)"],
        [["Panadol Extra 24 tabs", "B2610-M1", "1 box", "68.00", "68.00"]],
        lang="en",
    )
    joined = "".join(_cmap_destinations(pdf))
    # The map is per glyph, so a word is not one entry: every character it is built from has to be there.
    for text in ("Medicine", "B2610-M1", "68.00", "INV-2026-1062", "PharmaCore"):
        missing = [ch for ch in text if ch not in joined]
        assert not missing, f"the English receipt no longer yields {text!r}; missing {missing!r}"
    assert "\ufffd" not in joined, "a character on the English receipt has no text behind it (a missing glyph)"
