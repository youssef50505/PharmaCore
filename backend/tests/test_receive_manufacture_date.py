"""Receiving refuses a manufacture date in the future. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from app.core import clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ReceiveManufactureDateTests(_Base):
    locals().update(_INHERITED)

    def test_receive_refuses_a_future_manufacture_date(self):
        sid = self.mk_supplier()
        po_id = self.mk_po(sid, qty=4, cost=2.0)
        item_id = self.call("admin", "GET", "/api/purchases?limit=50").json()
        item_id = next(p for p in item_id if p["id"] == po_id)["items"][0]["id"]
        line = {"item_id": item_id, "quantity_received": 1, "batch_number": "MFG-FUT", "expiry_date": (clock.today() + timedelta(days=700)).isoformat()}
        bad = self.call("admin", "POST", f"/api/purchases/{po_id}/receive", {"items": [{**line, "manufacture_date": (clock.today() + timedelta(days=30)).isoformat()}]})
        self.assertEqual((bad.status_code, bad.json()["code"]), (400, "batch_dates_invalid"))
        ok = self.call("admin", "POST", f"/api/purchases/{po_id}/receive", {"items": [{**line, "manufacture_date": clock.today().isoformat()}]})
        self.assertEqual(ok.status_code, 200, ok.text)
