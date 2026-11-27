"""Egypt ETA E-Receipt v1.2 payload builder & ZATCA Phase-1 TLV QR encoder."""
from __future__ import annotations

import base64
import hashlib
from decimal import Decimal
from typing import Any

from app.core import clock
from app.models import Sale
from app.shared.services import D, money_round

_PAYMENT_METHOD_MAP = {
    "cash": "C",
    "card": "V",
    "instapay": "T",
    "wallet": "M",
    "credit": "O",
}


def _tlv_entry(tag: int, value: str) -> bytes:
    raw = (value or "").encode("utf-8")[:255]
    return bytes([tag, len(raw)]) + raw


def _format_tlv_amount(val: Any) -> str:
    if isinstance(val, str):
        return val.strip()
    return f"{money_round(D(val)):.2f}"


def encode_zatca_tlv(
    seller_name: str,
    tax_number: str,
    timestamp_iso: str,
    total_with_tax: Any,
    tax_amount: Any,
) -> str:
    """Encode the 5 standard ZATCA TLV fields into a Base64 QR payload string."""
    tlv = b"".join(
        [
            _tlv_entry(1, str(seller_name or "")),
            _tlv_entry(2, str(tax_number or "")),
            _tlv_entry(3, str(timestamp_iso or "")),
            _tlv_entry(4, _format_tlv_amount(total_with_tax)),
            _tlv_entry(5, _format_tlv_amount(tax_amount)),
        ]
    )
    return base64.b64encode(tlv).decode("ascii")


def is_eta_configured(settings: dict[str, str]) -> bool:
    """True when tax registration and ETA OAuth client credentials are configured."""
    tax_id = (settings.get("tax_number") or settings.get("eta_rin") or "").strip()
    client_id = (settings.get("eta_client_id") or "").strip()
    client_secret = (settings.get("eta_client_secret") or "").strip()
    return bool(tax_id and client_id and client_secret)


def build_eta_ereceipt_payload(sale: Sale, settings: dict[str, str]) -> dict[str, Any]:
    """Build canonical ETA E-Receipt v1.2 JSON plus deterministic SHA-256 UUID and ZATCA TLV QR."""
    issued_at = sale.created_at or clock.now()
    date_iso = issued_at.strftime("%Y-%m-%dT%H:%M:%SZ")

    seller_name = (
        settings.get("pharmacy_name_ar")
        or settings.get("pharmacy_name_en")
        or "PharmaCore Pharmacy"
    ).strip()
    tax_number = (settings.get("tax_number") or settings.get("eta_rin") or "").strip()
    currency = (settings.get("currency") or "EGP").strip() or "EGP"

    total_dec = money_round(D(sale.total_amount))
    tax_dec = money_round(D(sale.tax_amount))
    net_dec = money_round(max(Decimal("0"), total_dec - tax_dec))
    invoice_disc_dec = money_round(D(sale.discount_amount))
    subtotal_dec = money_round(D(sale.subtotal))

    seed_str = (
        f"pharmacore:{sale.id}:{sale.invoice_number}:{sale.branch_id}:"
        f"{date_iso}:{total_dec:.2f}"
    )
    receipt_uuid = hashlib.sha256(seed_str.encode("utf-8")).hexdigest()

    qr_tlv = encode_zatca_tlv(
        seller_name=seller_name,
        tax_number=tax_number,
        timestamp_iso=date_iso,
        total_with_tax=total_dec,
        tax_amount=tax_dec,
    )

    branch_code = getattr(sale.branch, "code", None) or str(sale.branch_id)
    branch_street = getattr(sale.branch, "address", "") or ""
    buyer_name = (
        (sale.customer_name or "").strip()
        or (
            ((sale.customer.name_ar or sale.customer.name_en) if sale.customer else "")
        ).strip()
        or "Walk-in Customer"
    )
    buyer_phone = (
        (sale.customer_phone or "").strip()
        or ((sale.customer.phone if sale.customer else "") or "").strip()
    )

    item_data = []
    for it in sale.items or []:
        med = getattr(it, "medicine", None)
        egs_code = (getattr(med, "egs_tax_code", "") or "").strip()
        barcode = (getattr(med, "barcode", "") or "").strip()
        item_type = "EGS" if egs_code.startswith("EG-") else "GS1"
        item_code = egs_code or barcode or str(it.medicine_id)
        line_total_dec = money_round(D(it.line_total))
        line_disc_dec = money_round(D(it.discount_amount))
        item_entry: dict[str, Any] = {
            "internalCode": str(it.medicine_id),
            "description": it.medicine_name_ar or it.medicine_name_en,
            "itemType": item_type,
            "itemCode": item_code,
            "unitType": "EA",
            "quantity": float(it.quantity),
            "unitPrice": float(D(it.unit_price)),
            "netSale": float(line_total_dec),
            "totalSale": float(money_round(line_total_dec + line_disc_dec)),
            "total": float(line_total_dec),
            "commercialDiscountData": (
                [{"amount": float(line_disc_dec), "description": "Line Discount"}]
                if line_disc_dec > 0
                else []
            ),
            "taxableItems": [],
        }
        item_data.append(item_entry)

    return {
        "header": {
            "dateTimeIssued": date_iso,
            "receiptNumber": sale.invoice_number,
            "uuid": receipt_uuid,
            "previousUUID": "",
            "currency": currency,
            "exchangeRate": 0,
        },
        "documentType": {
            "receiptType": "SR" if sale.status == "refunded" else "S",
            "typeVersion": "1.2",
        },
        "seller": {
            "rin": tax_number,
            "companyTradeName": seller_name,
            "branchCode": branch_code,
            "branchAddress": {
                "country": "EG",
                "governate": "",
                "regionCity": "",
                "street": branch_street,
                "buildingNumber": "",
            },
            "deviceSerialNumber": (settings.get("eta_pos_serial") or f"POS-{sale.branch_id}").strip(),
            "activityCode": (settings.get("eta_activity_code") or "4772").strip(),
        },
        "buyer": {
            "type": "P",
            "id": "",
            "name": buyer_name,
            "mobileNumber": buyer_phone,
        },
        "itemData": item_data,
        "totalSales": float(money_round(subtotal_dec + invoice_disc_dec)),
        "netAmount": float(net_dec),
        "taxTotals": (
            [{"taxType": "T1", "amount": float(tax_dec)}]
            if tax_dec > 0
            else []
        ),
        "totalAmount": float(total_dec),
        "paymentMethod": _PAYMENT_METHOD_MAP.get((sale.payment_method or "cash").lower(), "C"),
        "qr_tlv": qr_tlv,
    }
