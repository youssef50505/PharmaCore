"""The inventory page's cost column is the server's number, not the screen's arithmetic.

A batch holds whole boxes PLUS the loose tablets of an opened box, priced pro-rata per box - the rule the
valuation card (_expiry_cost) and the expirations page already use. The overview sent only `quantity` and
`purchase_price`, so the page multiplied 2 boxes by 100 and printed 200 for stock the card above it counted at
250, and a batch whose boxes were all opened printed 0.00 for stock that is physically on the shelf.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_loose_valuation import LooseValuationTests  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class BatchRowCostTests(_Base):
    locals().update(_INHERITED)

    def make_med(self, barcode, batches, cost=100, sell=150):
        """batches: list of (quantity, loose_units). One box = 1 strip x 10 tablets, cost is per box."""
        return LooseValuationTests.make_med(self, barcode, batches, cost=cost, sell=sell)

    def overview(self, query=""):
        r = self.call("admin", "GET", f"/api/inventory/overview{query}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def row(self, number):
        return next(b for b in self.overview()["batches"] if b["batch_number"] == number)

    def test_the_row_carries_the_loose_tablets_and_the_servers_cost(self):
        """2 whole boxes + 5 loose of 10 at 100 a box = 2.5 boxes = 250, not 2 x 100 = 200."""
        self.make_med("ROWCOST", [(2, 5)])
        row = self.row("ROWCOST-B0")
        self.assertEqual(row["loose_units"], 5)
        self.assertEqual(row["units_per_box"], 10)
        self.assertEqual(row["cost_value"], 250.0)
        self.assertNotEqual(row["cost_value"], row["quantity"] * row["purchase_price"])

    def test_a_batch_whose_boxes_are_all_opened_is_not_worth_zero(self):
        """quantity 0 and five tablets left: the row used to read 0 and 0.00."""
        self.make_med("ROWLOOSE", [(0, 5)])
        row = self.row("ROWLOOSE-B0")
        self.assertEqual((row["quantity"], row["loose_units"], row["cost_value"]), (0, 5, 50.0))

    def test_the_row_cost_is_the_same_number_the_expirations_page_gives(self):
        """One batch, one value: the two pages must not disagree about what the same stock is worth."""
        self.make_med("ROWCOST2", [(3, 4)])
        row = self.row("ROWCOST2-B0")
        r = self.call("admin", "GET", "/api/expirations?limit=500")
        self.assertEqual(r.status_code, 200, r.text)
        buckets = r.json()["buckets"]
        exp = next(x for k in buckets for x in buckets[k] if x["id"] == row["id"])
        self.assertEqual(row["cost_value"], exp["cost_value"])
        self.assertEqual(row["loose_units"], exp["loose_units"])

    def test_the_rows_add_up_to_the_valuation_card(self):
        """The tie that stops the two screens drifting: every live row's cost, summed, is the card's total."""
        self.make_med("ROWTIE1", [(2, 5)])
        self.make_med("ROWTIE2", [(0, 3)])
        self.make_med("ROWTIE3", [(4, 0)])
        data = self.overview("?batch_status=active")
        rows = [b for b in data["batches"] if b["quantity"] > 0 or b["loose_units"] > 0]
        self.assertGreaterEqual(len(rows), 3)
        self.assertEqual(round(sum(b["cost_value"] for b in rows), 2),
                         round(data["valuation"]["cost_value"], 2))

    def test_a_role_that_cannot_see_cost_gets_no_cost_field_at_all(self):
        """An omitted field, never a zero: a zero would print as a real cost on any report built from this payload.

        The assistant is the hardest case - the owner has granted them the page, so the page loads and every row
        reaches their screen; only the money must not.
        """
        self.make_med("ROWCOSTHIDE", [(2, 5)])
        users = self.call("admin", "GET", "/api/users").json()
        aid = next(u["id"] for u in users if u["username"] == "assistant")
        r = self.call("admin", "PUT", f"/api/users/{aid}/permissions",
                      {"allow": ["page:inventory"], "deny": []})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("assistant", "GET", "/api/inventory/overview")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["batches"])
        for row in data["batches"]:
            self.assertNotIn("cost_value", row)
            self.assertNotIn("purchase_price", row)
            self.assertIn("loose_units", row)  # the quantity is not money: it stays
        self.assertNotIn("cost_value", data["valuation"])
