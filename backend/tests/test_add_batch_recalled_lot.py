"""Critic D41: the Add batch screen (POST /api/medicines/batches) must refuse a lot under an open recall,
like receiving a purchase does. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_batch_recall as _br  # noqa: E402
from test_batch_recall import clock  # noqa: E402

_Base = _br.BatchRecallTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class AddBatchRecalledLotTests(_Base):
    locals().update(_INHERITED)

    def test_adding_a_batch_of_a_recalled_lot_is_refused(self):
        med, ids, br, sup = self.lot("RD41")
        self.assertEqual(self.open_recall(med).status_code, 200)
        body = {"medicine_id": med, "branch_id": br[0], "batch_number": "LOT-A", "expiry_date": (clock.today() + timedelta(days=300)).isoformat(),
                "quantity": 5, "purchase_price": 3}
        r = self.call("admin", "POST", "/api/medicines/batches", body)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_recalled"), r.text)
        ok = self.call("admin", "POST", "/api/medicines/batches", {**body, "batch_number": "LOT-B"})
        self.assertEqual(ok.status_code, 200, ok.text)
