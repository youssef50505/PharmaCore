"""Catalog import: rows of one product that name the same lot must become one opening batch.

`_merge_lots` builds its key two different ways - `(batch_number, expiry)` when it wants to merge and
`((batch_number, expiry), index)` when it inserts - so the merge branch was unreachable and every row
became its own lot. The apply path then writes two movements for what is one batch, and the preview
reports two opening batches where one is written.
"""
import datetime as dt
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.catalog.importing.planner import _merge_lots, plan_catalog  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402
from app.modules.catalog.importing.validation import CleanRow  # noqa: E402

FUT = dt.date.today() + dt.timedelta(days=400)


def _lot(number: str, expiry, qty: int) -> dict:
    return {"batch_number": number, "expiry_date": expiry, "quantity": qty}


class MergeLotsTests(unittest.TestCase):
    def test_the_same_batch_number_and_expiry_is_one_lot(self):
        merged = _merge_lots([_lot("B1", FUT, 5), _lot("B1", FUT, 3)])
        self.assertEqual(1, len(merged))
        self.assertEqual(8, merged[0]["quantity"])
        self.assertEqual("B1", merged[0]["batch_number"])

    def test_a_different_expiry_stays_a_separate_lot(self):
        merged = _merge_lots([_lot("B1", FUT, 5), _lot("B1", FUT + dt.timedelta(days=30), 3)])
        self.assertEqual(2, len(merged))

    def test_a_different_batch_number_stays_a_separate_lot(self):
        merged = _merge_lots([_lot("B1", FUT, 5), _lot("B2", FUT, 3)])
        self.assertEqual(2, len(merged))

    def test_unnamed_lots_of_one_product_and_expiry_are_one_lot(self):
        merged = _merge_lots([_lot("", FUT, 5), _lot("", FUT, 3)])
        self.assertEqual(1, len(merged))
        self.assertEqual(8, merged[0]["quantity"])


class PlanLotTests(unittest.TestCase):
    def _row(self, line: int, barcode: str, qty: int) -> CleanRow:
        return CleanRow(line=line, data={"barcode": barcode, "name_en": "Cetamol", "purchase_price": Decimal("5"),
                                        "selling_price": Decimal("8"), "lot": _lot("B1", FUT, qty)})

    def test_two_rows_of_one_product_with_one_lot_plan_one_opening_batch(self):
        plan = plan_catalog([self._row(2, "OS-MERGE", 5), self._row(3, "OS-MERGE", 3)], [], ImportOptions())
        creates = [i for i in plan.items if i.action == "create"]
        self.assertEqual(1, len(creates), [i.as_dict() for i in plan.items])
        self.assertEqual({"units": 8, "lots": 1}, creates[0].as_dict()["opening_stock"])


if __name__ == "__main__":
    unittest.main()
