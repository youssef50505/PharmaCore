"""A filed VAT month does not move: input VAT follows the day the goods arrived, not the order (#1967).

A 3x100 order carries 42.00 of supplier VAT. Two boxes arrive on 20 November and the last one on 5 December. The
November return may claim the 28.00 of the two boxes it received - and nothing else. Measured on main: the report
read 28.00 while the order was half received and 42.00 the moment December's box landed, because the month was taken
from the order's receipt date while the amount was the share of everything received so far. A filed return that
grows after the fact is the defect.

The receipts themselves are the record: every receipt writes its stock movements with the day and the cost it was
priced at, so the tax of a month is the difference the receipts made in it - `share(received by the end of the
month) - share(received by its start)`, rounded once.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inpvatmonth_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ivm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, Medicine, PurchaseOrder, PurchaseOrderItem, StockMovement,  # noqa: E402
                        Supplier, SupplierPayment, User)
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

NOV = datetime(2019, 11, 20, 10, 0, 0)
DEC = datetime(2019, 12, 5, 10, 0, 0)


class InputVatMonthFrozen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SupplierPayment).delete()
            db.query(PurchaseOrderItem).delete()
            db.query(PurchaseOrder).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            med = db.query(Medicine).order_by(Medicine.id).first()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            po = PurchaseOrder(po_number="IVM-1967", supplier_id=sup.id, branch_id=br.id, status="received",
                               order_date=date(2019, 11, 1), received_date=date(2019, 11, 20),
                               tax_amount=42, created_by=admin.id)
            db.add(po)
            db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=med.id, quantity_ordered=3,
                                     quantity_received=3, unit_cost=100))
            db.add(cls._movement(po, med, br, admin, NOV, 2))
            db.commit()
            cls.po_id, cls.med_id, cls.br_id, cls.admin_id = po.id, med.id, br.id, admin.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post(
            "/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @staticmethod
    def _movement(po, med, br, admin, at, boxes):
        """The receipt row the receive endpoint writes: the day, the box it was priced at, and the tablets it added."""
        return StockMovement(medicine_id=med.id, branch_id=br.id, movement_type="purchase",
                             quantity_change=boxes, units_per_box=1, unit_cost=100,
                             reference_type="PO", reference_id=po.id,
                             reason=f"Received {po.po_number}", user_id=admin.id, created_at=at)

    def setUp(self):
        """Every test starts from the November receipt alone: the receipts are the record, so a second test must not
        inherit the December box an earlier one delivered."""
        db = SessionLocal()
        try:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == self.po_id).one()
            med = db.query(Medicine).filter(Medicine.id == self.med_id).one()
            admin = db.query(User).filter(User.id == self.admin_id).one()
            br = db.query(Branch).filter(Branch.id == self.br_id).one()
            db.query(StockMovement).filter(StockMovement.reference_type == "PO",
                                           StockMovement.reference_id == self.po_id).delete()
            db.add(self._movement(po, med, br, admin, NOV, 2))
            db.commit()
        finally:
            db.close()

    def _december_box_arrives(self):
        db = SessionLocal()
        try:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == self.po_id).one()
            med = db.query(Medicine).filter(Medicine.id == self.med_id).one()
            admin = db.query(User).filter(User.id == self.admin_id).one()
            br = db.query(Branch).filter(Branch.id == self.br_id).one()
            db.add(self._movement(po, med, br, admin, DEC, 1))
            db.commit()
        finally:
            db.close()

    def _input_vat(self, month):
        r = self.c.get(f"/api/reports/vat?month={month}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["input_vat"]

    def _goods_received(self, first, last):
        db = SessionLocal()
        try:
            return {e["memo"]: e for e in journal(db, first, last) if e["source"] == "purchases"}
        finally:
            db.close()

    def test_november_is_28_before_and_after_december_arrives(self):
        self.assertEqual(self._input_vat("2019-11"), 28.00, "two of the three boxes arrived in November")
        self._december_box_arrives()
        self.assertEqual(self._input_vat("2019-11"), 28.00,
                         "a December receipt must not change a November return that was already filed")

    def test_december_takes_the_tax_of_the_box_that_arrived_in_it(self):
        self._december_box_arrives()
        self.assertEqual(self._input_vat("2019-12"), 14.00, "the third box carried a third of the 42.00")

    def test_three_receipts_in_three_months_carry_the_whole_order(self):
        """The months have to add up to the order's own tax, to the piaster: 42.00 = 14.00 + 14.00 + 14.00."""
        db = SessionLocal()
        try:
            po = db.query(PurchaseOrder).filter(PurchaseOrder.id == self.po_id).one()
            med = db.query(Medicine).filter(Medicine.id == self.med_id).one()
            admin = db.query(User).filter(User.id == self.admin_id).one()
            br = db.query(Branch).filter(Branch.id == self.br_id).one()
            db.query(StockMovement).filter(StockMovement.reference_type == "PO",
                                           StockMovement.reference_id == self.po_id).delete()
            for at in (NOV, DEC, datetime(2020, 1, 10, 10, 0, 0)):
                db.add(self._movement(po, med, br, admin, at, 1))
            db.commit()
        finally:
            db.close()
        months = [self._input_vat(m) for m in ("2019-11", "2019-12", "2020-01")]
        self.assertEqual(months, [14.00, 14.00, 14.00], "a box a month, a third of the 42.00 each")
        self.assertAlmostEqual(sum(months), 42.00, places=2, msg=f"the months must carry the order's whole tax: {months}")

    def test_the_ledger_books_each_receipt_on_its_own_day(self):
        self._december_box_arrives()
        nov = self._goods_received(date(2019, 11, 1), date(2019, 11, 30))
        self.assertEqual(len(nov), 1, f"one receipt in November: {sorted(nov)}")
        lines = {a: float(d) for a, d, _c in next(iter(nov.values()))["lines"]}
        self.assertEqual(lines["2100"], 28.00, f"November's input VAT: {lines}")
        self.assertEqual(lines["1200"], 200.00, f"November's received value: {lines}")
        dec = self._goods_received(date(2019, 12, 1), date(2019, 12, 31))
        self.assertEqual(len(dec), 1, f"one receipt in December: {sorted(dec)}")
        lines = {a: float(d) for a, d, _c in next(iter(dec.values()))["lines"]}
        self.assertEqual(lines["2100"], 14.00, f"December's input VAT: {lines}")


if __name__ == "__main__":
    unittest.main()
