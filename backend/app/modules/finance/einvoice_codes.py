"""ETA e-receipt code tables and fixed values used by the receipt builder.

Source: https://sdk.invoicing.eta.gov.eg/codes/ and the Retail Receipt v1.2 page
(https://sdk.invoicing.eta.gov.eg/documents/retail-receipt-v1-2/). Checked 2026-11-27.
"""
from __future__ import annotations

# A pharmacy sells goods to the final consumer, so the Retail Receipt v1.2 document type applies.
# ETA lists "SR" for the retail sale receipt and "RR" for the retail return receipt. The generic
# Receipt v1.2 page uses "s" and "r" instead. Which type a taxpayer may issue depends on the
# activity code on the ETA profile, so the type is a config value (see EtaConfig.receipt_types).
RECEIPT_TYPE_SALE = "SR"
RECEIPT_TYPE_RETURN = "RR"
TYPE_VERSION = "1.2"

# ETA payment method codes: C cash, V visa, CC cash with contractor, VC visa with contractor,
# VO voucher, PR promotion, GC gift card, P points, O others.
PAYMENT_METHOD_CODES = frozenset({"C", "V", "CC", "VC", "VO", "PR", "GC", "P", "O"})
_PAYMENT_METHOD_MAP = {
    "cash": "C",
    "card": "V",
    "visa": "V",
    "instapay": "O",
    "wallet": "O",
    "credit": "O",
}

# Order delivery mode: FC from the company place, TC transported by the company, TO by others.
DELIVERY_MODE_COUNTER = "FC"
DELIVERY_MODE_OWN_DRIVER = "TC"

# Unit type codes from the ETA unit table (UN/ECE Rec 20).
UNIT_TYPE_BOX = "BOX"
UNIT_TYPE_EACH = "EA"
_UNIT_MAP = {"box": UNIT_TYPE_BOX, "tablet": UNIT_TYPE_EACH, "strip": UNIT_TYPE_EACH}

TAX_TYPE_VAT = "T1"
TAX_SUBTYPE_GENERAL = "V009"  # General item sales (VAT at the general rate).

BUYER_TYPE_PERSON = "P"
BUYER_TYPE_BUSINESS = "B"

# ETA requires the national ID when a person buys for this much or more (receipt v1.2 and newer).
BUYER_ID_REQUIRED_FROM_EGP = 150000

MAX_RECEIPTS_PER_SUBMISSION = 500
MAX_SUBMISSION_BYTES = 1_500_000
MAX_LINES_PER_RECEIPT = 300
# A receipt must reach ETA within 24 hours of issue. After that a late submission request is needed.
SUBMIT_DEADLINE_HOURS = 24
# Return receipts are accepted up to 540 days after the sales receipt.
MAX_RETURN_AGE_DAYS = 540


def payment_method_code(method: str | None) -> str:
    key = (method or "cash").strip().lower()
    return _PAYMENT_METHOD_MAP.get(key, "O")


def unit_type_code(unit: str | None) -> str:
    return _UNIT_MAP.get((unit or "box").strip().lower(), UNIT_TYPE_EACH)
