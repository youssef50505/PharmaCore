"""What identifies an item to ETA: the EGS tax code first, the GTIN barcode second (#1846).

Two receipts were refused or mis-declared on the counter:

  * an item that carries an EGS code but no GTIN was refused outright, because the builder only accepted an EGS code
    that started with the literal prefix "EG-". The item was complete; the check was the thing that was wrong.
  * an item that carries both was declared GS1 with the GTIN, and its EGS tax code was ignored - the same prefix
    check, falling through to the barcode.

The order is now a value in the module (ITEM_IDENTITIES), not the order two `if`s happen to be written in, and it is
asserted here so a later edit cannot reorder it by accident.

The stored value is the open dependency: `egs_tax_code` is not written by the catalogue yet (#1846 part 1), so in the
app today every item reaches this function with an empty code. These tests call the builder directly, which is where
the defect lives; the receipt in the running app starts declaring EGS codes when part 1 lands.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_einvoice_receipt as base  # noqa: E402  (its own settings and helpers)

from app.modules.finance import einvoice  # noqa: E402
from app.modules.finance.einvoice import ReceiptBuildError  # noqa: E402


def receipt_for(medicine):
    sale = base.sale([base.item(1, 1, 100.0, 100.0, m=medicine)], 100.0, 0.0, 0.0, 100.0)
    return base.build_sale_receipt(sale, base.CFG, base.SETTINGS, "")


def test_an_item_with_only_an_egs_code_gets_its_receipt():
    """The code does not have to wear the "EG-" prefix to be an EGS code: the item has one, so it is a complete item."""
    doc = receipt_for(base.med(code="100001-0001", barcode=""))
    line = doc["itemData"][0]
    assert (line["itemType"], line["itemCode"]) == ("EGS", "100001-0001")


def test_the_egs_code_wins_when_the_item_has_both():
    """EGS is the tax identifier and the GTIN is a commercial barcode, so an item with both is an EGS item."""
    doc = receipt_for(base.med(code="100001-0001", barcode="6221234567890"))
    line = doc["itemData"][0]
    assert (line["itemType"], line["itemCode"]) == ("EGS", "100001-0001")
    assert line["itemCode"] != "6221234567890", "the GTIN is the commercial barcode, not the tax identifier"


def test_a_gtin_only_item_still_declares_gs1():
    doc = receipt_for(base.med(code="", barcode="6221234567890"))
    line = doc["itemData"][0]
    assert (line["itemType"], line["itemCode"]) == ("GS1", "6221234567890")


def test_the_precedence_is_declared_not_implicit():
    order = [item_type for item_type, _attr in einvoice.ITEM_IDENTITIES]
    assert order == ["EGS", "GS1"], order
    assert einvoice.ITEM_IDENTITIES[0] == ("EGS", "egs_tax_code")


def test_a_barcode_that_is_not_a_gtin_is_not_used_as_one():
    """A short or non-numeric `barcode` is not a GTIN, so it cannot stand in as an item code."""
    with pytest.raises(ReceiptBuildError) as caught:
        receipt_for(base.med(code="", barcode="123"))
    assert any("no ETA item code" in problem for problem in caught.value.problems), caught.value.problems


def test_an_item_with_neither_still_says_what_is_missing():
    with pytest.raises(ReceiptBuildError) as caught:
        receipt_for(base.med(code="", barcode=""))
    text = " ".join(caught.value.problems)
    assert "Panadol" in text and "no ETA item code" in text, text
