"""The buyer's national ID or commercial register reaches the ETA receipt (#1727).

Neither existed on the customer or the invoice, so the receipt could never identify a buyer - and the builder already
refused any invoice from EGP 150000 with a message about a field that had no way to be filled.
"""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_buyer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'buyer.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.finance import einvoice_codes as codes  # noqa: E402
from app.modules.finance.einvoice import LineBase, _assemble, _buyer_identity  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402

SETTINGS = {
    "eta_enabled": "1", "eta_rin": "123456789", "eta_pos_serial": "POS-1", "eta_branch_code": "0",
    "eta_branch_governorate": "IS", "eta_branch_region_city": "Ismailia", "eta_branch_street": "Street",
    "eta_branch_building": "1", "pharmacy_name_ar": "صيدلية",
}


def _line():
    return LineBase(internal_code="1", description="Item", item_type="GS1", item_code="6221001000019",
                    unit_type="EA", quantity=Decimal("1"), unit_price=Decimal("100"), pre_net=Decimal("100"),
                    net=Decimal("100"), tax=Decimal("14"))


def _doc(**buyer):
    cfg = load_config(SETTINGS)
    return _assemble(cfg=cfg, lines=[_line()], rate=Decimal("14"), issued_at=datetime(2026, 12, 7, 10, 0),
                     receipt_number="INV-1", previous_uuid="", receipt_type=codes.RECEIPT_TYPE_SALE,
                     payment_method=codes.payment_method_code("cash"), delivery_mode=codes.DELIVERY_MODE_COUNTER,
                     buyer_name="Buyer", buyer_phone="01000000000", **buyer)


class BuyerIdentityTests(unittest.TestCase):
    def test_a_person_buyer_carries_the_national_id(self):
        doc = _doc(buyer_national_id="29001011201234")
        self.assertEqual(doc["buyer"]["type"], codes.BUYER_TYPE_PERSON)
        self.assertEqual(doc["buyer"]["nationalId"], "29001011201234")
        self.assertNotIn("registrationNumber", doc["buyer"])

    def test_a_business_buyer_carries_the_commercial_register_and_the_business_type(self):
        doc = _doc(buyer_registration_number="123456")
        self.assertEqual(doc["buyer"]["type"], codes.BUYER_TYPE_BUSINESS)
        self.assertEqual(doc["buyer"]["registrationNumber"], "123456")

    def test_a_buyer_with_neither_still_makes_a_valid_person_receipt(self):
        doc = _doc()
        self.assertEqual(doc["buyer"]["type"], codes.BUYER_TYPE_PERSON)
        self.assertNotIn("nationalId", doc["buyer"])
        self.assertNotIn("registrationNumber", doc["buyer"])

    def test_the_invoice_snapshot_wins_over_the_customer_row(self):
        sale = SimpleNamespace(buyer_national_id="29001011201234", buyer_registration_number="",
                               customer=SimpleNamespace(national_id="11111111111111", commercial_register=""))
        self.assertEqual(_buyer_identity(sale)[0], "29001011201234")

    def test_an_old_invoice_falls_back_to_the_customer_row(self):
        sale = SimpleNamespace(buyer_national_id="", buyer_registration_number="",
                               customer=SimpleNamespace(national_id="11111111111111", commercial_register="999"))
        self.assertEqual(_buyer_identity(sale), ("11111111111111", "999"))


if __name__ == "__main__":
    unittest.main()
