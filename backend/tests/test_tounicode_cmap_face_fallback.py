"""The ToUnicode map reads the font's own cmap; when no registered face matches, it must fall back, not go empty.

reportlab hands the CMap builder the name it embedded (``AAAAAA+Amiri-Regular``). If a future reportlab or a font
rename makes that lookup miss, an empty map would drop every Arabic letter from the extracted text while the paper
still looked right. The miss therefore falls back to the map this function wrote before it read the cmap - the
subset in reportlab's order with NFKC applied, which is what main printed - and logs the face once so the gap is
visible instead of silent.
"""
import logging

from reportlab.pdfbase import ttfonts

from app.shared.pdf import _CMAP_FALLBACKS, _install_logical_tounicode, _register_arabic_fonts


def _builder():
    _install_logical_tounicode()
    return ttfonts.makeToUnicodeCMap


def test_an_unknown_face_falls_back_to_the_subset_order_instead_of_an_empty_map(caplog):
    make = _builder()
    with caplog.at_level(logging.WARNING):
        cmap = make("XXXXXX+No-Such-Face", [0x41, 0x42])

    assert cmap, "an unknown face must not produce an empty ToUnicode map"
    # exactly what this function wrote before it read the font's cmap: the subset in reportlab's order
    assert "<00> <0041>" in cmap
    assert "<01> <0042>" in cmap
    assert "2 beginbfchar" in cmap
    assert any("XXXXXX+No-Such-Face" in record.getMessage() for record in caplog.records), (
        "the fallback has to name the face it could not match"
    )


def test_the_fallback_is_announced_once_per_face(caplog):
    make = _builder()
    _CMAP_FALLBACKS.clear()
    with caplog.at_level(logging.WARNING):
        make("YYYYYY+No-Such-Face", [0x41])
        make("YYYYYY+No-Such-Face", [0x41])
    said = [r for r in caplog.records if "YYYYYY+No-Such-Face" in r.getMessage()]
    assert len(said) == 1, "one warning per face, not one per page"


def test_a_registered_face_still_maps_through_its_own_cmap():
    _register_arabic_fonts()
    make = _builder()
    # 0xFEE3 is the presentation form of an Arabic letter; the map must come back as that letter, never a NUL
    cmap = make("AAAAAA+Amiri-Regular", [0xFEE3])
    assert cmap
    assert "<00> <0000>" not in cmap
