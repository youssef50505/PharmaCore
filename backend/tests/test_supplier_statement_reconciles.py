"""The supplier statement has to add up on its face, because it is the sheet a supplier reconciles.

The measured statement, from the owner's production walk: GET /api/suppliers/2/statement returned opening_balance
0.00, total_purchased 12,430.00, total_paid 500.00 and balance_due 19,720.00, while its itemised lines added to
11,930.00. The 7,790.00 that bridged the gap was one unlabelled `other_adjustments`, and credit note CN-2026-0001
(410.00) did not appear anywhere: it was netted inside that bucket, as 8,200.00 of balance from before the statement
starts minus 410.00.

A supplier holding that sheet cannot reconcile it, and a supplier who cannot reconcile a statement calls the pharmacy.
The closing figure is right (the ageing and the payables total agree with 19,720.00); only the route to it was hidden.
So this pins the route: opening balance, purchases, credit notes (with their numbers), payments, and the closing, each
labelled and adding up (#1613).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sup_statement_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'sup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Medicine, PartyOpeningBalance, PurchaseOrder, PurchaseOrderItem, Supplier, SupplierCreditNote, SupplierPayment,
)
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


class SupplierStatementReconcilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            # a supplier of this test's own, so the demo seed's orders and payments are not in the statement
            sup = Supplier(name_en="Statement Supplier", name_ar="مورد كشف الحساب", payment_terms="Net 30",
                           balance_due=D("19720.00"), is_active=True)
            db.add(sup)
            db.commit()
            cls.supplier_id = sup.id
            # no opening row was ever recorded: the 8,200.00 on the account predates every document printed below,
            # so it prints in the line the sheet calls "balance carried on the supplier account", and the credit
            # note gets a line of its own
            med = db.query(Medicine).first()
            # a received order: 10 boxes at 1,130.00 net = 11,300.00 plus 1,130.00 invoice VAT = 12,430.00 owed
            po = PurchaseOrder(po_number="PO-STMT-1", supplier_id=sup.id, branch_id=1, status="received",
                               total_amount=D("12430.00"), paid_amount=D("0"), tax_amount=D("1130.00"),
                               order_date=clock.today(), received_date=clock.today(), created_by=1,
                               created_at=now - timedelta(days=3))
            db.add(po)
            db.commit()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=med.id, quantity_ordered=10,
                                     quantity_received=10, unit_cost=D("1130.00")))
            db.add(SupplierCreditNote(credit_number="CN-2026-0001", supplier_id=sup.id, purchase_order_id=po.id,
                                      medicine_id=med.id, quantity=1, unit="box", amount=D("410.00"),
                                      applied_amount=D("410.00"), reason="returned box",
                                      created_by=1, created_at=now - timedelta(days=2)))
            db.add(SupplierPayment(supplier_id=sup.id, amount=D("500.00"), payment_method="cash",
                                   reference_no="RCPT-1", paid_by=1, paid_at=now - timedelta(days=1)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.get(f"/api/suppliers/{cls.supplier_id}/statement", headers=cls.h)
        assert r.status_code == 200, r.text
        cls.st = r.json()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_five_printed_lines_add_up_to_the_closing_balance(self):
        opening = D(str(self.st["opening_balance"]))
        purchases = D(str(self.st["total_purchased"]))
        credits = D(str(self.st["credits_applied"]))
        paid = D(str(self.st["total_paid"]))
        closing = D(str(self.st["balance_due"]))
        self.assertEqual(purchases, D("12430.00"), "the received order plus its invoice VAT")
        self.assertEqual(credits, D("410.00"))
        self.assertEqual(paid, D("500.00"))
        self.assertEqual(closing, D("19720.00"), "the closing figure is not changed by this work")
        adj = D(str(self.st["other_adjustments"]))
        # 0.00 + 12,430.00 - 410.00 - 500.00 + 8,200.00 = 19,720.00, and the 8,200.00 is the balance the account
        # carried before any document on this sheet (no opening row was ever recorded for it, so it stays labelled
        # an adjustment - the label #1066 pinned - instead of being renamed an opening balance)
        self.assertEqual(opening, D("0.00"))
        self.assertEqual(adj, D("8200.00"))
        self.assertEqual(opening + purchases - credits - paid + adj, closing)

    def test_the_credit_note_is_a_line_with_its_number(self):
        notes = self.st["credit_notes"]
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["credit_number"], "CN-2026-0001")
        self.assertEqual(D(str(notes[0]["applied_amount"])), D("410.00"))
        # the credit note is not folded into the adjustments line either: that line carries the 8,200.00 alone
        self.assertNotEqual(D(str(self.st["other_adjustments"])), D("7790.00"))
        self.assertEqual(D(str(self.st["other_adjustments"])), D("8200.00"))

    def test_an_opening_row_wins_and_the_residual_stays_labelled(self):
        # when the owner did record an opening balance, that number is used as recorded and whatever else moved the
        # balance is printed as its own labelled adjustment, so the lines still add up
        db = SessionLocal()
        try:
            db.add(PartyOpeningBalance(kind="supplier", party_id=self.supplier_id, as_of=clock.today(),
                                       amount=D("7000.00")))
            db.commit()
        finally:
            db.close()
        r = self.c.get(f"/api/suppliers/{self.supplier_id}/statement", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        st = r.json()
        opening = D(str(st["opening_balance"]))
        adj = D(str(st["other_adjustments"]))
        self.assertEqual(opening, D("7000.00"))
        # 7,000.00 + 12,430.00 - 410.00 - 500.00 = 18,520.00, so 1,200.00 is left as a labelled adjustment
        self.assertEqual(adj, D("1200.00"))
        self.assertEqual(opening + D(str(st["total_purchased"])) - D(str(st["credits_applied"]))
                         - D(str(st["total_paid"])) + adj, D(str(st["balance_due"])))
        db = SessionLocal()
        try:
            db.query(PartyOpeningBalance).filter_by(kind="supplier", party_id=self.supplier_id).delete()
            db.commit()
        finally:
            db.close()
