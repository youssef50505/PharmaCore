"""The till's money maths is pinned to the server's own answers.

backend/tests/fixtures/pos_golden.json holds what POST /api/sales answered for every basket in
scripts/pos_golden.py. This test fails when the committed file and the generator disagree, which
happens for one of two reasons, and both are the drift the fixture exists to catch (#1411):

* the sale maths changed and the fixture was not regenerated - run
  `python scripts/generate_pos_golden.py` and commit the diff with the change;
* the generator no longer reproduces what the API answers - then the till is being checked against
  something the server does not do.

The frontend half (frontend/src/modules/pos/lib/posGolden.test.ts) reads the same file and asserts
that computeTotals reproduces every number in it, so a change to one side without the other fails.
"""
import json
from decimal import Decimal
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_posgolden_test_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'golden.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.pos_golden import FIXTURE_PATH, build_fixture, dump_fixture  # noqa: E402

SERVER_KEYS = ("subtotal", "gross_subtotal", "discount_amount", "tax_amount", "total_amount", "wallet_fee",
               "company_share", "customer_due")
INPUT_KEYS = ("invoiceDiscount", "redeemPoints", "paymentMethod", "cap", "taxRatePct", "walletFeePct")


class PosGoldenFixtureTests(unittest.TestCase):
    def test_the_committed_fixture_is_what_the_server_answers_today(self):
        committed = FIXTURE_PATH.read_text(encoding="utf-8")
        self.assertEqual(
            dump_fixture(build_fixture()), committed,
            "pos_golden.json is stale: run `python scripts/generate_pos_golden.py` and commit the diff",
        )

    def test_the_subtotal_is_the_net_and_the_gross_has_its_own_field(self):
        """#2088: the server's `subtotal` is the gross of the lines, and the till's computeTotals answers `netLines`.

        One field cannot carry both meanings. When `subtotal` was moved to the gross, the till's golden test kept
        comparing `netLines` with it and three cases went red by exactly their line discount (6.67 against 10.00,
        154.67 against 168.00, 350.50 against 352.25). The split is explicit now, and this test keeps it that way.
        """
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        for case in fixture["cases"]:
            with self.subTest(case=case["name"]):
                line_discounts = sum((Decimal(str(line.get("discount") or 0)) for line in case["cart"]), Decimal("0"))
                net = Decimal(case["server"]["subtotal"])
                gross = Decimal(case["server"]["gross_subtotal"])
                self.assertEqual(
                    gross - net, line_discounts,
                    "gross_subtotal - subtotal must be exactly the discounts the cashier put on the lines",
                )

    def test_every_money_value_is_a_fixed_two_decimal_string(self):
        # SQLite answers 68.0 where Postgres answers 68: the fixture is written and compared as fixed decimal
        # text so both engines produce the same bytes (the postgres suite failed on a float/int split once)
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        money = ("subtotal", "gross_subtotal", "discount_amount", "tax_amount", "total_amount", "wallet_fee",
                 "customer_due")
        for case in fixture["cases"]:
            with self.subTest(case=case["name"]):
                for key in money:
                    self.assertIsInstance(case["server"][key], str, key)
                    self.assertRegex(case["server"][key], r"^\d+\.\d{2}$", key)
                self.assertIsInstance(case["inputs"]["invoiceDiscount"], str)
                for med in case["medicines"]:
                    self.assertIsInstance(med["selling_price"], str)
                    self.assertRegex(med["selling_price"], r"^\d+\.\d{2}$")

    def test_every_case_carries_the_numbers_both_sides_compare(self):
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(fixture["cases"]), 12, "the fixture lost cases")
        for case in fixture["cases"]:
            with self.subTest(case=case["name"]):
                self.assertTrue(case["why"], "every case says why it is there")
                for key in SERVER_KEYS:
                    self.assertIn(key, case["server"])
                for key in INPUT_KEYS:
                    self.assertIn(key, case["inputs"])
                self.assertGreater(len(case["cart"]), 0)

    def test_the_half_piaster_case_is_in_the_fixture(self):
        # #1411: 10.05 at 10% is 1.005 of tax, and the server's half-up is 1.01. If this case ever
        # leaves the fixture the till can drift back to 1.00 without a test noticing.
        fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        halves = [c for c in fixture["cases"]
                  if c["inputs"]["taxRatePct"] == 10 and c["server"]["subtotal"] == "10.05"]
        self.assertEqual(len(halves), 1, "the half-piaster tax case is missing")
        self.assertEqual(halves[0]["server"]["tax_amount"], "1.01")
        self.assertEqual(halves[0]["server"]["total_amount"], "11.06")


if __name__ == "__main__":
    unittest.main()
