"""Money leaves the API as a JSON number with its exact digits (#2543).

The defect this pins: money columns were read as float, so an exact NUMERIC column arrived in Python as a double
and the answer left as one. Reading the column as Decimal fixes half of it; if the encoder then casts back to
float to satisfy json.dumps, the arithmetic was exact and the answer is a double anyway, and nothing on the wire
says so. These assertions are on the text, not on float equality, because float equality is what hid it.

No database is needed: this is the boundary itself.
"""
import json
import unittest
from decimal import Decimal

import pytest

from app.core.json_money import ExactJSONResponse, dump_exact


class TestExactWire(unittest.TestCase):
    def test_trailing_zeros_are_kept_as_written(self):
        # 141294.00 is what the column holds; a float would print 141294.0 and the cents would be gone from the text
        self.assertEqual(dump_exact({"inventory": Decimal("141294.00")}), '{"inventory":141294.00}')

    def test_a_sum_of_decimals_has_no_binary_noise(self):
        # 0.1 + 0.2 is 0.30000000000000004 as doubles; as decimals it is 0.3 and the wire says so
        self.assertEqual(dump_exact({"total": Decimal("0.1") + Decimal("0.2")}), '{"total":0.3}')

    def test_a_four_decimal_price_keeps_every_digit(self):
        self.assertEqual(dump_exact([Decimal("68.0000"), Decimal("2.6750")]), "[68.0000,2.6750]")

    def test_the_body_is_a_json_number_not_a_string(self):
        body = dump_exact({"amount": Decimal("12.34")})
        self.assertEqual(json.loads(body, parse_float=Decimal), {"amount": Decimal("12.34")})

    def test_nested_containers_and_plain_values_are_untouched(self):
        self.assertEqual(
            dump_exact({"rows": [{"ok": True, "n": None, "s": "x"}], "n": 3}),
            '{"rows":[{"ok":true,"n":null,"s":"x"}],"n":3}',
        )

    def test_a_non_finite_money_value_is_refused_rather_than_sent(self):
        for bad in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
            with pytest.raises(ValueError):
                dump_exact({"amount": bad})

    def test_an_unknown_type_still_raises_instead_of_being_stringified(self):
        with pytest.raises(TypeError):
            dump_exact({"when": object()})

    def test_the_response_renders_a_decimal_as_a_number(self):
        response = ExactJSONResponse({"amount": Decimal("1000.50")})
        self.assertEqual(response.body, b'{"amount":1000.50}')
        self.assertEqual(response.headers["content-type"], "application/json")
