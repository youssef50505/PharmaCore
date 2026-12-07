"""A receipt line can never be discounted by a negative amount, and the document ties to the piastre (#1686).

Measured shape from the issue: with the discount split broken, line 12 of a twelve-line basket came out at netSale
1.05 against a unit price of 1.00, with its share of the invoice discount missing from the payload entirely - and
`validate_receipt` returned no problems. A second shape: a line whose tax came out negative had its tax item dropped,
so the lines disagreed with the header by 0.04 and the builder's five-piastre tolerance let it through.
"""
import os
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path

import pytest

os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.finance.einvoice import ReceiptBuildError, build_sale_receipt  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.finance.einvoice_validation import validate_receipt  # noqa: E402
from tests.test_einvoice_receipt import CFG, SETTINGS, item, sale  # noqa: E402

WHEN = datetime(2026, 1, 15, 14, 30, 0)


def good_doc():
    s = sale([item(1, 2, 50.0, 100.0)], 100.0, 0.0, 14.0, 114.0)
    return build_sale_receipt(s, CFG, SETTINGS, previous_uuid="")


def test_a_clean_receipt_still_passes():
    assert validate_receipt(good_doc(), now_utc=datetime(2027, 1, 1)) == []


def test_a_line_sold_at_one_pound_cannot_net_one_point_zero_five():
    doc = good_doc()
    doc["itemData"][0]["unitPrice"] = 1.0
    doc["itemData"][0]["quantity"] = 1.0
    doc["itemData"][0]["totalSale"] = 1.0
    doc["itemData"][0]["netSale"] = 1.05
    doc["itemData"][0]["total"] = 1.19
    doc["itemData"][0]["taxableItems"] = [{"taxType": "T1", "amount": 0.14, "rate": 14, "subType": "V009", "subTypeName": "VAT"}]
    problems = validate_receipt(doc, now_utc=datetime(2027, 1, 1))
    assert any("above its own totalSale" in p for p in problems), problems


def test_a_negative_additional_discount_is_refused():
    doc = good_doc()
    doc["itemData"][0]["additionalCommercialDiscount"] = {"amount": -0.01}
    assert any("must not be negative" in p for p in validate_receipt(doc, now_utc=datetime(2027, 1, 1)))


def test_a_negative_commercial_discount_share_is_refused():
    doc = good_doc()
    doc["itemData"][0]["commercialDiscountData"] = [{"amount": -0.01}]
    assert any("negative amount" in p for p in validate_receipt(doc, now_utc=datetime(2027, 1, 1)))


def test_a_line_that_charges_tax_with_no_tax_item_is_refused():
    from decimal import Decimal

    doc = good_doc()
    doc["itemData"][0]["taxableItems"] = []
    doc["itemData"][0]["total"] = Decimal(str(doc["itemData"][0]["netSale"])) + Decimal("0.14")
    problems = validate_receipt(doc, now_utc=datetime(2027, 1, 1))
    assert any("charges tax with no taxableItems entry" in p for p in problems), problems


def test_a_zero_tax_sale_is_not_refused_for_having_no_tax_items():
    """An exempt medicine carries no VAT block; that must stay legal (the guard is about tax with no item behind it)."""
    s = sale([item(1, 2, 50.0, 100.0)], 100.0, 0.0, 0.0, 100.0)
    doc = build_sale_receipt(s, CFG, SETTINGS, previous_uuid="")
    assert not doc["itemData"][0].get("taxableItems")
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []
