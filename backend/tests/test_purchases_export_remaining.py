"""Purchases export: Remaining counts only goods received and unpaid, so the total agrees with supplier balances.
A pending or cancelled order owes nothing; a partly received one owes the received value only."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook  # noqa: E402

from tests.test_purchases import PurchaseTests as _Base  # noqa: E402


class PurchasesExportRemaining(_Base):
    def test_export_remaining_matches_what_is_owed(self):
        sid = self.mk_supplier()
        pending = self.mk_po(sid, 4, 15.0)                      # ordered 60, nothing received
        recv = self.mk_po(sid, 4, 25.0)                         # received 100, pay 30
        self.receive(recv, 4, batch="PX1")
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments",
                                   {"supplier_id": sid, "purchase_order_id": recv, "amount": 30}).status_code, 200)
        part = self.mk_po(sid, 10, 10.0)                        # ordered 100, 4 received = 40
        self.receive(part, 4, batch="PX2")
        gone = self.mk_po(sid, 2, 10.0)
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{gone}/cancel").status_code, 200)
        bal = self.supplier(sid)["balance_due"]                 # 70 + 40
        self.assertEqual(bal, 110.0)
        r = self.call("admin", "GET", "/api/reports/export?report_type=purchases&fmt=xlsx")
        ws = load_workbook(io.BytesIO(r.content)).active
        by_status = {}
        po_no = {p: next(x for x in self.call("admin", "GET", "/api/purchases").json() if x["id"] == p)["po_number"]
                 for p in (pending, recv, part, gone)}
        for row in ws.iter_rows(values_only=True):
            for k, n in po_no.items():
                if row[0] == n:
                    by_status[k] = row[7]
        self.assertEqual(by_status[pending], 0)
        self.assertEqual(by_status[gone], 0)
        self.assertEqual(by_status[recv], 70)
        self.assertEqual(by_status[part], 40)
        rows = list(ws.iter_rows(values_only=True))
        total_row = next(row for row in rows if row[1] and "orders" in str(row[1]))
        listed = sum(float(row[7]) for row in rows[1:] if row is not total_row and isinstance(row[7], (int, float)))
        self.assertAlmostEqual(float(total_row[7]), listed, places=2)  # the total row is the sum of the column
        # and my supplier's four orders owe exactly its balance
        self.assertEqual(by_status[recv] + by_status[part], bal)


del _Base
