"""The purchases report per supplier: what was bought and paid in a period, on the supplier statement's own
basis, so a row equals that supplier's statement and the months add up to the whole period."""
import io
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models import PurchaseOrder, SupplierPayment  # noqa: E402
from support import header_row_index  # noqa: E402
from tests.test_purchases import PurchaseTests as _Base  # noqa: E402


class PurchasesBySupplierReport(_Base):
    def report(self, role="admin", q=""):
        r = self.call(role, "GET", "/api/reports/purchases-by-supplier" + q)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def row_of(self, data, sid):
        return next((r for r in data["rows"] if r["supplier_id"] == sid), None)

    def test_a_supplier_row_equals_its_statement(self):
        sid = self.mk_supplier()
        recv = self.mk_po(sid, 4, 25.0)                     # received 4 x 25 = 100
        self.receive(recv, 4, batch="PB1")
        self.mk_po(sid, 3, 10.0)                            # ordered only: buys nothing
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments",
                                   {"supplier_id": sid, "amount": 30}).status_code, 200)

        data = self.report()
        row = self.row_of(data, sid)
        self.assertIsNotNone(row)
        statement = self.call("admin", "GET", f"/api/suppliers/{sid}/statement").json()
        self.assertAlmostEqual(row["purchased"], statement["total_purchased"], places=2)
        self.assertAlmostEqual(row["paid"], statement["total_paid"], places=2)
        self.assertAlmostEqual(row["balance_due"], statement["balance_due"], places=2)
        self.assertEqual(row["orders"], 1)                  # the pending order is not a purchase
        self.assertAlmostEqual(row["net_movement"], 70.0, places=2)
        # the totals row is the sum of the rows
        self.assertAlmostEqual(data["totals"]["purchased"],
                               sum(r["purchased"] for r in data["rows"]), places=2)
        self.assertAlmostEqual(data["totals"]["paid"], sum(r["paid"] for r in data["rows"]), places=2)

    def test_the_months_of_a_period_add_up_to_the_whole_period(self):
        sid = self.mk_supplier()
        today = clock.today()
        old = self.mk_po(sid, 2, 20.0)                      # 40, dated ten days back
        self.receive(old, 2, batch="PB2")
        new = self.mk_po(sid, 4, 25.0)                      # 100, today
        self.receive(new, 4, batch="PB3")
        self.call("admin", "POST", "/api/suppliers/payments", {"supplier_id": sid, "amount": 25})
        db = SessionLocal()
        try:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == old).first()
            po.order_date = today - timedelta(days=10)
            pay = db.query(SupplierPayment).filter(SupplierPayment.supplier_id == sid).first()
            pay.paid_at = pay.paid_at - timedelta(days=10)
            db.commit()
        finally:
            db.close()

        whole = self.row_of(self.report(q=f"?date_from={today - timedelta(days=20)}&date_to={today}"), sid)
        first = self.row_of(self.report(q=f"?date_from={today - timedelta(days=20)}&date_to={today - timedelta(days=10)}"), sid)
        second = self.row_of(self.report(q=f"?date_from={today - timedelta(days=9)}&date_to={today}"), sid)
        self.assertAlmostEqual(whole["purchased"], 140.0, places=2)
        self.assertAlmostEqual(first["purchased"] + second["purchased"], whole["purchased"], places=2)
        self.assertAlmostEqual(first["paid"] + second["paid"], whole["paid"], places=2)
        self.assertAlmostEqual(first["purchased"], 40.0, places=2)
        self.assertAlmostEqual(second["purchased"], 100.0, places=2)

    def test_export_ties_to_the_report_and_carries_arabic_labels(self):
        sid = self.mk_supplier()
        po = self.mk_po(sid, 2, 30.0)
        self.receive(po, 2, batch="PB4")                    # 60
        data = self.report()
        r = self.call("admin", "GET", "/api/reports/export?report_type=purchases_by_supplier&fmt=xlsx&lang=ar")
        self.assertEqual(r.status_code, 200, r.text)
        rows = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True))
        head = header_row_index(rows)
        self.assertIn("المشتريات (ج.م)", rows[head])
        self.assertIn("المستحق (ج.م)", rows[head])
        total = next(r for r in rows if r and r[0] == "الإجمالي")
        self.assertAlmostEqual(float(total[2]), data["totals"]["purchased"], places=2)
        self.assertAlmostEqual(float(total[3]), data["totals"]["paid"], places=2)
        self.assertEqual(int(total[1]), data["totals"]["orders"])

    def test_a_cancelled_order_and_a_payment_of_another_supplier_stay_out(self):
        mine = self.mk_supplier()
        other = self.mk_supplier()
        gone = self.mk_po(mine, 5, 10.0)
        self.assertEqual(self.call("admin", "POST", f"/api/purchases/{gone}/cancel").status_code, 200)
        kept = self.mk_po(mine, 1, 10.0)
        self.receive(kept, 1, batch="PB5")                  # 10
        other_po = self.mk_po(other, 1, 99.0)
        self.receive(other_po, 1, batch="PB6")              # 99 owed, then paid off
        self.assertEqual(self.call("admin", "POST", "/api/suppliers/payments",
                                   {"supplier_id": other, "amount": 99}).status_code, 200)
        mine_row = self.row_of(self.report(), mine)
        other_row = self.row_of(self.report(), other)
        self.assertAlmostEqual(mine_row["purchased"], 10.0, places=2)
        self.assertAlmostEqual(mine_row["paid"], 0.0, places=2)
        self.assertAlmostEqual(other_row["purchased"], 99.0, places=2)
        self.assertAlmostEqual(other_row["paid"], 99.0, places=2)
        self.assertAlmostEqual(other_row["net_movement"], 0.0, places=2)


del _Base
