"""A partial receipt stamps the PO's received_date (it was only set when the PO was fully received) and the FIRST
receipt wins: payables aging dates the due day from it, so goods that arrived today are not overdue because the
order was placed long ago, a later partial receipt does not push an older debt out of overdue. The ledger books each
"goods received" on the day its own receipt happened (#2150), never on the order's day and never on the stamp the
order carries: the stamp is for aging only.
Isolated temporary SQLite database."""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from app.core import clock  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models import PurchaseOrder  # noqa: E402
from app.modules.finance.ledger import journal  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class PartialReceiptDateTests(_Base):
    locals().update(_INHERITED)

    def test_partial_receipt_sets_received_date_aging_and_ledger_follow(self):
        sid = self.mk_supplier()  # Net 30
        po = self.mk_po(sid, qty=100, cost=10.0)
        db = SessionLocal()
        try:
            db.query(PurchaseOrder).filter(PurchaseOrder.id == po).first().order_date = clock.today() - timedelta(days=50)
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.receive(po, 10, batch=f"PR{sid}").status_code, 200)
        listed = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == po)
        self.assertEqual(listed["status"], "partial")
        self.assertEqual(listed["received_date"], clock.today().isoformat())
        e = next(x for x in self.call("admin", "GET", "/api/purchases/payables-aging").json()["suppliers"] if x["supplier_id"] == sid)
        self.assertEqual(e["balance_due"], 100.0)
        self.assertEqual(e["buckets"]["current"], 100.0)
        self.assertEqual(e["overdue_total"], 0.0)
        db = SessionLocal()
        try:
            today = clock.today()
            memo = f"Goods received {listed['po_number']}"
            on_receipt_day = [x for x in journal(db, today, today) if x["memo"] == memo]
            on_order_day = [x for x in journal(db, today - timedelta(days=50), today - timedelta(days=50)) if x["memo"] == memo]
        finally:
            db.close()
        self.assertEqual(len(on_receipt_day), 1)
        self.assertEqual(on_order_day, [])

    def test_a_later_partial_receipt_keeps_the_first_receipt_date(self):
        sid = self.mk_supplier()  # Net 30
        po = self.mk_po(sid, qty=100, cost=10.0)
        self.assertEqual(self.receive(po, 10, batch=f"FR1{sid}").status_code, 200)
        first_day = clock.today() - timedelta(days=40)  # pretend that first delivery was 40 days ago
        db = SessionLocal()
        try:
            db.query(PurchaseOrder).filter(PurchaseOrder.id == po).first().received_date = first_day
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.receive(po, 20, batch=f"FR2{sid}").status_code, 200)  # second partial, today
        listed = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == po)
        self.assertEqual(listed["received_date"], first_day.isoformat())
        e = next(x for x in self.call("admin", "GET", "/api/purchases/payables-aging").json()["suppliers"] if x["supplier_id"] == sid)
        self.assertEqual(e["balance_due"], 300.0)
        self.assertEqual(e["buckets"]["1-30"], 300.0)  # due 10 days ago, whole received value: the later partial does not reset it
        self.assertEqual(e["buckets"]["current"], 0.0)
        db = SessionLocal()
        try:
            memo = f"Goods received {listed['po_number']}"
            on_first_day = [x for x in journal(db, first_day, first_day) if x["memo"] == memo]
            today = clock.today()
            on_second_day = [x for x in journal(db, today, today) if x["memo"] == memo]
        finally:
            db.close()
        # #2150: the entry follows the receipt movement, not the stamped received_date. Both deliveries happened today
        # in this test - only the stamp was moved back 40 days - so today carries one entry per receipt and the
        # stamped day carries none.
        self.assertEqual(on_first_day, [])
        self.assertEqual(len(on_second_day), 2)
        booked = sum((d for x in on_second_day for a, d, _ in x["lines"] if a == "1200"), 0)
        self.assertAlmostEqual(float(booked), 300.0, places=2)
