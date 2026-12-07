"""A partial receipt stamps the PO's received_date (it was only set when the PO was fully received) and the FIRST
receipt wins: payables aging dates the due day from it, so goods that arrived today are not overdue because the
order was placed long ago, and a later partial receipt does not push an older debt out of overdue.

The ledger dates each receipt by the day it happened, not by the first receipt day and not by the order day. That
was changed on 2026-12-07 by decision: dating the later receipt's goods entry on the FIRST receipt day is how a
December receipt moved a closed November ledger (#2150), and it is the same rule #1967 revokes for input VAT. A
movement belongs to the month it happened in.
Isolated temporary SQLite database."""
import sys
from datetime import date, datetime, time, timedelta
from unittest import mock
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

    def test_a_later_partial_receipt_books_in_its_own_month(self):
        """Was `..._keeps_the_first_receipt_date` until 2026-12-07: that name asserted the rule that a later partial
        receipt is booked on the first receipt day, which is the defect #2150 describes (a December receipt writing
        into a closed November ledger). The PO's received_date still keeps the first receipt day - payables aging is
        dated from it - but the goods entry follows the day the goods arrived."""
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
        # Both receipts happened today; only the PO's received_date was backdated. So the goods entry is today's and
        # nothing may be written on the backdated first day (that is what used to put December's goods in November).
        # The ledger keeps one entry per purchase order per day, so both receipts share it: 10 boxes at 10.00 plus
        # 20 at 10.00 = 300.00.
        self.assertEqual(on_first_day, [])
        self.assertEqual(len(on_second_day), 1)
        self.assertEqual(sum(float(d) for e in on_second_day for _, d, _ in e["lines"]), 300.0)

    def test_two_receipts_in_two_months_keep_the_year_total_and_each_month_its_share(self):
        """Nothing may be lost or doubled when the receipt months differ: November takes its 10 boxes, December its
        20, and the year holds the 300.00 that was received. Measured on the old rule, the second receipt's entry
        landed in November, so November held 300.00 and December nothing (#2150)."""
        sid = self.mk_supplier()  # Net 30
        last_month_day = (clock.today().replace(day=1) - timedelta(days=1)).replace(day=15)
        nov_first, nov_last = last_month_day.replace(day=1), last_month_day
        with mock.patch("app.core.clock.now", return_value=datetime.combine(last_month_day, time(10, 0))):
            po = self.mk_po(sid, qty=100, cost=10.0)
            self.assertEqual(self.receive(po, 10, batch=f"TM1{sid}").status_code, 200)
            po_number = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == po)["po_number"]
        self.assertEqual(self.receive(po, 20, batch=f"TM2{sid}").status_code, 200)  # today, the next month
        today = clock.today()
        db = SessionLocal()
        try:
            memo = f"Goods received {po_number}"
            nov = [e for e in journal(db, nov_first, nov_last) if e["memo"] == memo]
            dec = [e for e in journal(db, today.replace(day=1), today) if e["memo"] == memo]
            year = [e for e in journal(db, nov_first, today) if e["memo"] == memo]
        finally:
            db.close()
        debit = lambda rows: round(sum(float(d) for e in rows for _, d, _ in e["lines"]), 2)  # noqa: E731
        self.assertEqual(debit(nov), 100.0)  # 10 boxes at 10.00, in the month they arrived
        self.assertEqual(debit(dec), 200.0)  # 20 boxes at 10.00, in the month they arrived
        self.assertEqual(debit(year), 300.0)  # the year holds what was received: nothing lost, nothing doubled
        self.assertEqual(len(year), 2)
