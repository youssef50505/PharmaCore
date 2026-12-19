"""The invoice history row carries what came back on the invoice, and how much (#2393).

The return dialog was fixed to show the money before it is confirmed. The history row was the other half of the
issue: a fully returned invoice kept reading "مكتملة" with no badge and no amount, so the only place the money
showed was the shift drawer total at the end of the day. The row now carries the money the returns on that invoice
posted - the sum of `sale_returns.refund_amount` - and whether every line came back.

The amount is the sum of what the server posted, not the payment and not the invoice total: on INV-2026-1065 the
customer paid 400.00 and a full return posted 68.00 (that gap is #2387, measured separately). The row has to show
68.00, because 68.00 is the money that left the drawer.

Isolated temporary SQLite database, one per module.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_history_refund_2393_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refund.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today as clock_today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import MedicineBatch, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class HistoryRefundSummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # two different medicines with stock to sell and to take back
            batches = (db.query(MedicineBatch)
                       .filter(MedicineBatch.quantity >= 3, MedicineBatch.expiry_date > clock_today())
                       .order_by(MedicineBatch.quantity.desc()).all())
            picked, seen = [], set()
            for b in batches:
                if b.medicine_id in seen:
                    continue
                seen.add(b.medicine_id)
                picked.append(b.medicine_id)
                if len(picked) == 2:
                    break
            assert len(picked) == 2, "the seed has no two medicines deep enough for a sale and a return"
            cls.med_a, cls.med_b = picked
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.branch = r.json()["user"]["branch_id"]
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": cls.branch,
                                                                   "opening_cash": 500}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- helpers ------------------------------------------------------------------------

    def _sell(self, *medicine_ids):
        """One box of each medicine on one cash invoice, paid in cash."""
        made = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": self.branch, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": mid, "unit": "box", "quantity": 1} for mid in medicine_ids]})
        self.assertEqual(200, made.status_code, made.text)
        return made.json()

    def _return(self, sale, line_index, quantity=1):
        line = sale["items"][line_index]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={
            "items": [{"sale_item_id": line["id"], "quantity": quantity, "unit": "box", "condition": "sellable"}],
            "reason": "customer"})
        self.assertEqual(200, r.status_code, r.text)
        self.assertNotIn("pending", r.json(), "the demo owner has no approval limit; this return must post")
        return r.json()

    def _row(self, sale):
        r = self.c.get(f"/api/sales?branch_id={self.branch}&limit=40&q={sale['invoice_number']}", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        rows = [row for row in r.json() if row["invoice_number"] == sale["invoice_number"]]
        self.assertEqual(1, len(rows), f"the history did not return exactly one row for {sale['invoice_number']}")
        return rows[0]

    def _posted(self, sale):
        """What the returns table holds for this invoice: the figure the row is supposed to repeat."""
        db = SessionLocal()
        try:
            rows = db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).all()
            return len(rows), sum((Decimal(str(r.refund_amount)) for r in rows), Decimal("0"))
        finally:
            db.close()

    # --- the tests ----------------------------------------------------------------------

    def test_an_invoice_with_no_return_says_none(self):
        row = self._row(self._sell(self.med_a))
        self.assertEqual({"state": "none", "count": 0, "amount": 0.0}, row["refund"],
                         "an invoice nobody returned must not wear a refund badge")

    def test_a_partial_return_is_partial_and_shows_the_money(self):
        sale = self._sell(self.med_a, self.med_b)
        posted = self._return(sale, 0)
        row = self._row(sale)
        count, amount = self._posted(sale)
        self.assertEqual("partial", row["refund"]["state"],
                         "one of the two lines is still on the shelf, so the invoice is not fully back")
        self.assertEqual(1, row["refund"]["count"])
        self.assertAlmostEqual(float(amount), row["refund"]["amount"], places=2)
        self.assertAlmostEqual(float(posted["refund_amount"]), row["refund"]["amount"], places=2,
                               msg="the row repeats the refund the return posted")

    def test_a_full_return_is_full_and_the_amount_is_the_sum_of_the_returns(self):
        sale = self._sell(self.med_a, self.med_b)
        first = self._return(sale, 0)
        second = self._return(sale, 1)
        row = self._row(sale)
        count, amount = self._posted(sale)
        self.assertEqual(2, count)
        self.assertEqual("full", row["refund"]["state"], "every line came back, so the invoice is fully returned")
        self.assertEqual(2, row["refund"]["count"])
        self.assertAlmostEqual(float(first["refund_amount"]) + float(second["refund_amount"]),
                               row["refund"]["amount"], places=2,
                               msg="the row adds the returns up; it does not report only the last one")
        self.assertAlmostEqual(float(amount), row["refund"]["amount"], places=2)

    def test_the_amount_is_what_left_the_drawer_even_when_it_is_less_than_the_payment(self):
        # the shape of INV-2026-1065: the customer hands over more than the return gives back (#2387)
        sale = self._sell(self.med_a)
        self._return(sale, 0)
        row = self._row(sale)
        self.assertEqual("full", row["refund"]["state"])
        self.assertLess(row["refund"]["amount"], row["amount_paid"],
                        "a refund is not the payment: the row shows the money the return posted")
        count, amount = self._posted(sale)
        self.assertAlmostEqual(float(amount), row["refund"]["amount"], places=2)

    def test_the_history_query_count_does_not_grow_with_the_refund_badges(self):
        # the page asks for up to 200 invoices; the summary is one grouped query for the page, not one per row
        from sqlalchemy import event
        counted = {"n": 0}

        def cnt(*a, **k):
            counted["n"] += 1

        event.listen(engine, "before_cursor_execute", cnt)
        try:
            small = self.c.get(f"/api/sales?branch_id={self.branch}&limit=1", headers=self.h)
            small_count = counted["n"]
            counted["n"] = 0
            large = self.c.get(f"/api/sales?branch_id={self.branch}&limit=40", headers=self.h)
            large_count = counted["n"]
        finally:
            event.remove(engine, "before_cursor_execute", cnt)
        self.assertEqual((200, 200), (small.status_code, large.status_code))
        self.assertEqual(small_count, large_count,
                         f"the refund summary added a query per invoice: {small_count} vs {large_count}")


if __name__ == "__main__":
    unittest.main()
