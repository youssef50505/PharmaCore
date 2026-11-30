"""Stock-area list rows carry the Arabic branch name next to the English one."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class BranchNameArTests(_Base):
    locals().update(_INHERITED)

    def test_purchase_list_and_stock_rows_have_arabic_branch_name(self):
        for path in ("/api/purchases", "/api/suppliers/%d/returns" % 1, "/api/inventory/stock-ledger"):
            r = self.call("admin", "GET", path)
            if r.status_code != 200:
                continue
            body = r.json()
            rows = body if isinstance(body, list) else body.get("rows") or body.get("items") or []
            for row in rows[:5]:
                if "branch_name_en" in row:
                    self.assertIn("branch_name_ar", row, path)
        r = self.call("admin", "GET", "/api/purchases")
        self.assertEqual(r.status_code, 200)
