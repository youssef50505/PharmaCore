"""ETA retail receipt builder, canonical serialization, UUID and local validation (no database)."""
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.finance import einvoice_codes as codes  # noqa: E402
from app.modules.finance.einvoice import (  # noqa: E402
    ReceiptBuildError,
    build_return_receipt,
    build_sale_receipt,
    qr_content,
    utc_iso,
)
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.finance.einvoice_serialization import (  # noqa: E402
    batch_hash,
    format_number,
    from_wire_json,
    receipt_uuid,
    serialize,
    to_wire_json,
)
from app.modules.finance.einvoice_validation import validate_receipt  # noqa: E402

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
WHEN = datetime(2026, 1, 15, 14, 30, 0)  # Cairo wall time, UTC+2 in January


def med(code="EG-100001-0001", barcode="6221234567890"):
    return SimpleNamespace(egs_tax_code=code, barcode=barcode, name_en="Panadol", name_ar="بنادول")


def item(i, qty, price, line_total, discount=0.0, unit="box", m=None):
    return SimpleNamespace(
        id=i, medicine_id=100 + i, medicine=m or med(), medicine_name_en="Panadol", medicine_name_ar="بنادول",
        quantity=qty, unit=unit, unit_price=price, line_total=line_total, discount_amount=discount,
    )


def sale(items, subtotal, discount, tax, total, method="cash", order_type="pickup"):
    return SimpleNamespace(
        id=1, invoice_number="INV-1", branch_id=1, items=items, subtotal=subtotal, discount_amount=discount,
        tax_amount=tax, total_amount=total, payment_method=method, status="completed", order_type=order_type,
        customer_name="", customer_phone="01001112233", customer=None, created_at=WHEN, branch=None,
    )


def test_serialize_follows_eta_algorithm():
    doc = {"a": {"b": "x"}, "c": [Decimal("1"), "y"], "d": ""}
    assert serialize(doc) == '"A""B""x""C""C""1.0""C""y""D"""'


def test_format_number_keeps_text_stable():
    assert format_number(Decimal("0")) == "0.0"
    assert format_number(Decimal("12.50")) == "12.5"
    assert format_number(Decimal("0.123456")) == "0.12346"
    assert format_number(2) == "2.0"
    assert format_number(Decimal("-0.000001")) == "0.0"


def test_uuid_ignores_existing_uuid_and_changes_with_chain():
    s = sale([item(1, 2, 50.0, 100.0)], 100.0, 0.0, 14.0, 114.0)
    a = build_sale_receipt(s, CFG, SETTINGS, previous_uuid="")
    b = build_sale_receipt(s, CFG, SETTINGS, previous_uuid=a["header"]["uuid"])
    assert len(a["header"]["uuid"]) == 64
    assert a["header"]["uuid"] == receipt_uuid(a)
    assert a["header"]["uuid"] != b["header"]["uuid"]
    assert b["header"]["previousUUID"] == a["header"]["uuid"]
    assert build_sale_receipt(s, CFG, SETTINGS, previous_uuid="")["header"]["uuid"] == a["header"]["uuid"]


def test_wire_json_round_trip_keeps_hash():
    s = sale([item(1, 3, 33.3333, 99.99)], 99.99, 0.0, 14.0, 113.99)
    doc = build_sale_receipt(s, CFG, SETTINGS, previous_uuid="")
    text = to_wire_json(doc)
    again = from_wire_json(text)
    assert serialize(again) == serialize(doc)
    assert receipt_uuid(again) == doc["header"]["uuid"]
    assert to_wire_json(again) == text


def test_sale_receipt_passes_local_validation_and_totals_match():
    # `Sale.subtotal` is the gross of the lines, so the line's own 2.00 is in it and is not in `Sale.discount_amount`,
    # which carries the invoice's 11.80 only - the shape the sale is written in since #2088. Same document as before.
    s = sale([item(1, 2, 50.0, 100.0), item(2, 1, 20.0, 18.0, discount=2.0)], 120.0, 11.8, 14.87, 121.07)
    doc = build_sale_receipt(s, CFG, SETTINGS, previous_uuid="")
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []
    assert doc["documentType"] == {"receiptType": "SR", "typeVersion": "1.2"}
    assert doc["totalAmount"] == Decimal("121.07")
    assert doc["netAmount"] == Decimal("106.2")
    assert doc["header"]["dateTimeIssued"] == "2026-01-15T12:30:00Z"
    assert doc["header"]["orderdeliveryMode"] == "FC"
    assert doc["paymentMethod"] == "C"
    lines = doc["itemData"]
    assert lines[1]["commercialDiscountData"] == [{"amount": Decimal("2.0"), "description": "Line discount"}]
    assert sum(i["additionalCommercialDiscount"]["amount"] for i in lines) == Decimal("11.8")
    assert sum(t["amount"] for i in lines for t in i["taxableItems"]) == Decimal("14.87")
    assert doc["taxTotals"] == [{"taxType": "T1", "amount": Decimal("14.87")}]
    assert doc["seller"]["rin"] == "774552901"


def test_a_mixed_basket_declares_each_lines_own_vat():
    """#1683: the exempt line is on the document with its own 0% block, and the taxable line keeps 14%."""
    taxable = item(1, 1, 100.0, 100.0)
    exempt = item(2, 1, 100.0, 100.0)
    taxable.tax_treatment, taxable.tax_rate_pct, taxable.tax_amount = "shop", 14.0, 14.0
    exempt.tax_treatment, exempt.tax_rate_pct, exempt.tax_amount = "exempt", 0.0, 0.0
    doc = build_sale_receipt(sale([taxable, exempt], 200.0, 0.0, 14.0, 214.0), CFG, SETTINGS, "")
    rates = [i["taxableItems"][0]["rate"] for i in doc["itemData"]]
    assert rates == [Decimal("14.0"), Decimal("0.0")], rates
    assert doc["itemData"][1]["taxableItems"][0]["amount"] == Decimal("0")
    assert sum(t["amount"] for i in doc["itemData"] for t in i["taxableItems"]) == Decimal("14.0")
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []


def test_zero_tax_sale_has_no_tax_blocks():
    doc = build_sale_receipt(sale([item(1, 1, 50.0, 50.0)], 50.0, 0.0, 0.0, 50.0, method="card"), CFG, SETTINGS, "")
    assert "taxTotals" not in doc and "taxableItems" not in doc["itemData"][0]
    assert doc["paymentMethod"] == "V"
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []


def test_tablet_line_and_gs1_item_and_delivery_mode():
    m = med(code="", barcode="6221234567890")
    s = sale([item(1, 7, 1.5714, 11.0, unit="tablet", m=m)], 11.0, 0.0, 0.0, 11.0, order_type="delivery")
    doc = build_sale_receipt(s, CFG, SETTINGS, "")
    line = doc["itemData"][0]
    assert (line["itemType"], line["itemCode"], line["unitType"]) == ("GS1", "6221234567890", "EA")
    assert doc["header"]["orderdeliveryMode"] == "TC"
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []


def test_unit_price_rounding_never_leaves_negative_discount():
    s = sale([item(1, 3, 33.33, 100.0)], 100.0, 0.0, 0.0, 100.0)  # 3 x 33.33 = 99.99 < 100.00
    doc = build_sale_receipt(s, CFG, SETTINGS, "")
    assert "commercialDiscountData" not in doc["itemData"][0]
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []


def test_missing_item_code_and_settings_block_the_receipt():
    bad = sale([item(1, 1, 10.0, 10.0, m=med(code="", barcode="123"))], 10.0, 0.0, 0.0, 10.0)
    with pytest.raises(ReceiptBuildError) as exc:
        build_sale_receipt(bad, CFG, SETTINGS, "")
    assert any("no ETA item code" in p for p in exc.value.problems)
    empty_cfg = load_config({"tax_number": "123"}, env={})
    with pytest.raises(ReceiptBuildError) as exc2:
        build_sale_receipt(sale([item(1, 1, 10.0, 10.0)], 10.0, 0.0, 0.0, 10.0), empty_cfg, {}, "")
    text = " ".join(exc2.value.problems)
    assert "eta_pos_serial" in text and "tax_number" in text and "pharmacy_name" in text


def test_total_mismatch_is_refused():
    with pytest.raises(ReceiptBuildError) as exc:
        build_sale_receipt(sale([item(1, 1, 10.0, 10.0)], 10.0, 0.0, 0.0, 99.0), CFG, SETTINGS, "")
    assert "sale total" in str(exc.value)


def test_return_receipt_references_the_sale_and_splits_tax():
    s = sale([item(1, 2, 50.0, 100.0)], 100.0, 0.0, 14.0, 114.0)
    ret = SimpleNamespace(
        id=9, created_at=datetime(2026, 1, 16, 10, 0, 0), refund_method="cash",
        items=[SimpleNamespace(id=1, medicine_id=101, medicine=med(), unit="box", unit_price=50.0, quantity=1, amount=57.0, sale_item=None)],
    )
    ref = "a" * 64
    doc = build_return_receipt(ret, s, CFG, SETTINGS, previous_uuid="b" * 64, reference_uuid=ref)
    assert doc["documentType"]["receiptType"] == "RR"
    assert doc["header"]["referenceUUID"] == ref
    assert doc["totalAmount"] == Decimal("57.0")
    assert doc["netAmount"] == Decimal("50.0")
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []
    with pytest.raises(ReceiptBuildError):
        build_return_receipt(ret, s, CFG, SETTINGS, previous_uuid="", reference_uuid="")


def test_total_commercial_discount_must_match_the_lines():
    doc = build_sale_receipt(sale([item(1, 1, 100.0, 90.0, discount=10.0)], 90.0, 0.0, 0.0, 90.0), CFG, SETTINGS, "")
    assert doc["totalCommercialDiscount"] == Decimal("10.0")
    assert validate_receipt(doc, now_utc=datetime(2027, 1, 1)) == []
    doc["totalCommercialDiscount"] = Decimal("3")
    errors = validate_receipt(doc, now_utc=datetime(2027, 1, 1))
    assert any("totalCommercialDiscount must equal" in e for e in errors)


def test_validation_catches_tampering():
    doc = build_sale_receipt(sale([item(1, 2, 50.0, 100.0)], 100.0, 0.0, 14.0, 114.0), CFG, SETTINGS, "")
    doc["totalAmount"] = Decimal("500")
    doc["header"]["dateTimeIssued"] = "2999-01-01T00:00:00Z"
    errors = validate_receipt(doc)
    assert any("totalAmount" in e for e in errors)
    assert any("future" in e for e in errors)


def test_utc_conversion_follows_cairo_daylight_saving():
    assert utc_iso(datetime(2026, 1, 15, 14, 30)) == "2026-01-15T12:30:00Z"
    assert utc_iso(datetime(2026, 7, 15, 14, 30)) == "2026-07-15T11:30:00Z"


def test_qr_content_matches_eta_template():
    qr = qr_content(CFG, "f" * 64, "2026-01-15T12:30:00Z", Decimal("114"))
    assert qr == f"https://preprod.invoicing.eta.gov.eg/receipts/search/{'f' * 64}/share/2026-01-15T12:30Z#Total:114.000,IssuerRIN:774552901"


def test_batch_hash_depends_on_every_receipt():
    a = build_sale_receipt(sale([item(1, 2, 50.0, 100.0)], 100.0, 0.0, 14.0, 114.0), CFG, SETTINGS, "")
    b = build_sale_receipt(sale([item(1, 1, 50.0, 50.0)], 50.0, 0.0, 0.0, 50.0), CFG, SETTINGS, a["header"]["uuid"])
    assert len(batch_hash([a, b])) == 32
    assert batch_hash([a, b]) != batch_hash([b, a]) and batch_hash([a]) != batch_hash([a, b])


def test_receipt_codes_payment_and_units():
    assert codes.payment_method_code("instapay") == "O"
    assert codes.payment_method_code("CARD") == "V"
    assert codes.unit_type_code("box") == "BOX"
    assert codes.unit_type_code("tablet") == "EA"


def test_secrets_only_come_from_env():
    cfg = load_config({"eta_client_secret": "from-settings"}, env={"PHARMACORE_ETA_CLIENT_SECRET": "from-env"})
    assert cfg.client_secret == "from-env"
    assert "from-env" not in repr(cfg)
    assert load_config({"eta_client_secret": "x"}, env={}).client_secret == ""
