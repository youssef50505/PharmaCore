"""A line's VAT treatment reaches ETA as its own subtype, not as "general item sales" (#2188).

ETA's tax-type table (https://sdk.invoicing.eta.gov.eg/codes/tax-types/) separates:
  V003  Exempted good or service            سلعة أو خدمة معفاة
  V009  General Item sales                  سلع عامة
  V001  Export                              تصدير للخارج

The builder wrote `V009` on every line, so an exempt medicine reached the authority as a general-rate item charged
nothing: the exemption was invisible, and the declaration said the opposite of what the shop meant.
"""
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.finance.einvoice import ReceiptBuildError, build_sale_receipt  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402

SETTINGS = {
    "tax_number": "EG-774-552-901",
    "pharmacy_name_ar": "صيدلية الاختبار",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main street",
    "eta_branch_building": "12",
}
CFG = load_config(SETTINGS, env={})
WHEN = datetime(2026, 1, 15, 14, 30, 0)


def med():
    return SimpleNamespace(egs_tax_code="EG-100001-0001", barcode="6221234567890", name_en="Panadol", name_ar="بنادول")


def item(i, treatment, rate, tax, reason=None):
    row = SimpleNamespace(
        id=i, medicine_id=100 + i, medicine=med(), medicine_name_en="Panadol", medicine_name_ar="بنادول",
        quantity=1, unit="box", unit_price=100.0, line_total=100.0, discount_amount=0.0,
        tax_treatment=treatment, tax_rate_pct=rate, tax_amount=tax,
    )
    if reason is not None:
        row.tax_reason_code = reason
    return row


def sale(items, tax, total=None):
    subtotal = sum(i.line_total for i in items)
    return SimpleNamespace(
        id=1, invoice_number="INV-1", branch_id=1, items=items, subtotal=subtotal, discount_amount=0.0,
        tax_amount=tax, total_amount=subtotal + tax if total is None else total, payment_method="cash", status="completed", order_type="pickup",
        customer_name="", customer_phone="01001112233", customer=None, created_at=WHEN, branch=None,
    )


def subtypes(doc):
    return [i["taxableItems"][0]["subType"] for i in doc["itemData"]]


def test_an_exempt_line_is_declared_as_an_exempt_good():
    shop_line = item(1, "shop", 14.0, 14.0, reason="shop_default")
    exempt_line = item(2, "exempt", 0.0, 0.0, reason="vat_exempt_medicine")
    doc = build_sale_receipt(sale([shop_line, exempt_line], 14.0), CFG, SETTINGS, "")
    assert subtypes(doc) == ["V009", "V003"]


def test_a_zero_rated_export_line_is_declared_as_export():
    export_line = item(1, "zero", 0.0, 0.0, reason="zero_rated_export")
    doc = build_sale_receipt(sale([export_line], 0.0), CFG, SETTINGS, "")
    assert subtypes(doc) == ["V001"]


def test_a_zero_rate_with_no_official_code_refuses_the_receipt():
    """`zero` with the owner's own reason has no subtype in ETA's table: refuse, never declare it as general sales."""
    owner_zero = item(1, "zero", 0.0, 0.0, reason="owner_manual")
    with pytest.raises(ReceiptBuildError) as exc:
        build_sale_receipt(sale([owner_zero], 0.0), CFG, SETTINGS, "")
    assert "zero" in str(exc.value).lower()
