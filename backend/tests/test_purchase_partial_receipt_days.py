"""A partial delivery books on each receipt's own day, and a month close does not lock the rest of it out.

The ledger used to book a purchase order once, on its first receipt day, at the total received so far: the day the
balance of the delivery arrived booked nothing, the first day was rewritten after the fact, and once that first month
was closed the rest of the delivery could not be received at all (#1703). Isolated temporary SQLite database."""
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from app.core import clock  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models import PurchaseOrder, StockMovement  # noqa: E402
from app.modules.finance.ledger import journal, trial_balance  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}

FIRST_DAY = date(2026, 11, 26)


class PartialReceiptDaysTests(_Base):
    locals().update(_INHERITED)

    def _po_with_tax(self, qty=10, cost=100.0, tax=56.0):
        sid = self.mk_supplier()
        po = self.mk_po(sid, qty=qty, cost=cost)
        db = SessionLocal()
        try:
            db.query(PurchaseOrder).filter(PurchaseOrder.id == po).first().tax_amount = Decimal(str(tax))
            db.commit()
        finally:
            db.close()
        return sid, po

    def _move_receipt_to(self, po_id, day, batch):
        """Put the movement rows of one receipt on `day`: the test's stand-in for the clock at the counter."""
        db = SessionLocal()
        try:
            rows = (db.query(StockMovement)
                    .filter(StockMovement.movement_type == "purchase", StockMovement.reference_type == "PO",
                            StockMovement.reference_id == po_id)
                    .join(StockMovement.batch)
                    .all())
            for m in rows:
                if m.batch and m.batch.batch_number == batch:
                    m.created_at = m.created_at.replace(year=day.year, month=day.month, day=day.day)
            db.commit()
        finally:
            db.close()

    def _memo(self, po_id):
        return f"Goods received {self.po(po_id)['po_number']}"

    def _lines(self, day, po_id):
        db = SessionLocal()
        try:
            return [e for e in journal(db, day, day) if e["memo"] == self._memo(po_id)]
        finally:
            db.close()

    def _book(self, day, po_id, code):
        db = SessionLocal()
        try:
            tb = trial_balance(journal(db, day, day))
        finally:
            db.close()
        return next((Decimal(str(a["balance"])) for a in tb["accounts"] if a["code"] == code), Decimal("0"))

    def test_each_receipt_books_on_its_own_day_and_the_first_day_never_changes(self):
        sid, po = self._po_with_tax()  # 10 boxes at 100.00, 56.00 tax
        self.assertEqual(self.receive(po, 4, batch="PART-A").status_code, 200)
        self._move_receipt_to(po, FIRST_DAY, "PART-A")
        first_day_lines = self._lines(FIRST_DAY, po)
        self.assertEqual(len(first_day_lines), 1, "4 boxes are one entry on the day they arrived")
        self.assertEqual(first_day_lines[0]["lines"],
                         [("1200", Decimal("400.00"), Decimal("0")), ("2100", Decimal("56.00"), Decimal("0")),
                          ("2000", Decimal("0"), Decimal("456.00"))])
        # the figures a report for 26 November would have printed, before the rest of the delivery arrives
        before_1200, before_2000 = self._book(FIRST_DAY, po, "1200"), self._book(FIRST_DAY, po, "2000")

        self.assertEqual(self.receive(po, 6, batch="PART-B").status_code, 200)
        today = clock.today()
        second_day_lines = self._lines(today, po)
        self.assertEqual(len(second_day_lines), 1, "the balance is its own entry on the day it arrived")
        self.assertEqual(second_day_lines[0]["lines"],
                         [("1200", Decimal("600.00"), Decimal("0")), ("2000", Decimal("0"), Decimal("600.00"))],
                         "600.00 of goods and 600.00 owed, no second helping of the invoice's VAT")
        # the first day is exactly what it was, and the supplier is owed the whole delivery
        self.assertEqual(self._lines(FIRST_DAY, po)[0]["lines"], first_day_lines[0]["lines"])
        self.assertEqual(self._book(FIRST_DAY, po, "1200"), before_1200)
        self.assertEqual(self._book(FIRST_DAY, po, "2000"), before_2000)
        self.assertEqual(self.supplier(sid)["balance_due"], 1056.0)
        self.assertEqual(self.po(po)["status"], "received")

    def test_the_invoice_vat_is_charged_once_across_the_whole_delivery(self):
        sid, po = self._po_with_tax()
        self.assertEqual(self.receive(po, 4, batch="VAT-A").status_code, 200)
        self._move_receipt_to(po, FIRST_DAY, "VAT-A")
        self.assertEqual(self.receive(po, 6, batch="VAT-B").status_code, 200)
        db = SessionLocal()
        try:
            entries = [e for e in journal(db, FIRST_DAY, clock.today()) if e["memo"] == self._memo(po)]
        finally:
            db.close()
        tax = sum((d - c) for e in entries for a, d, c in e["lines"] if a == "2100")
        self.assertEqual(tax, Decimal("56.00"), "the invoice's VAT lands once, on the first receipt day")
        goods = sum((d - c) for e in entries for a, d, c in e["lines"] if a == "1200")
        self.assertEqual(goods, Decimal("1000.00"))

    def test_a_closed_month_does_not_stop_the_rest_of_the_delivery(self):
        sid, po = self._po_with_tax()
        self.assertEqual(self.receive(po, 4, batch="CLOSED-A").status_code, 200)
        self._move_receipt_to(po, FIRST_DAY, "CLOSED-A")
        closed = self.call("admin", "POST", "/api/ledger/periods/2026-11/close", {"reason": "November is done"})
        self.assertIn(closed.status_code, (200, 201), closed.text)
        november_entry = self._lines(FIRST_DAY, po)
        # the balance of the delivery arrives in December: it belongs to December and is receivable
        rest = self.receive(po, 6, batch="CLOSED-B")
        self.assertEqual(rest.status_code, 200, rest.text)
        self.assertEqual(self.po(po)["status"], "received")
        self.assertEqual(self.supplier(sid)["balance_due"], 1056.0)
        self.assertEqual(len(self._lines(clock.today(), po)), 1, "December gets its own entry")
        self.assertEqual(self._lines(FIRST_DAY, po)[0]["lines"], november_entry[0]["lines"],
                         "a closed month keeps the figures it was closed on")
