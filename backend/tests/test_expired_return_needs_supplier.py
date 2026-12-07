"""A supplier return needs a supplier: a batch with none is disposed of, not emptied.

Issue #1787: the "return to supplier" action on a batch with no supplier cleared the shelf and booked nothing. The
credit note, the payable it settles and the reference on the movement all hang off the supplier, so with none the row
was emptied, no credit note, no expense and no journal entry were written, and the stock ledger's closing dropped while
inventory (1200) did not move: the value of the goods left the shop and appeared in no report at all.

The action has to refuse, with a reason a pharmacist can act on, and the case has to land in the disposal that records
the loss (damage_loss). Nothing is cleared when it refuses.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exp_no_sup_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'nosup.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

from app.models import (Branch, Expense, Medicine, MedicineBatch, StockMovement, Supplier,  # noqa: E402
                        SupplierCreditNote)
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BOX_COST = 75.0
BOXES = 3
VALUE = BOX_COST * BOXES  # 225.00, the figure #1787 reported leaving the shelf with nothing recorded


class ExpiredReturnNeedsSupplierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            br = db.query(Branch).order_by(Branch.id).first()
            sup = db.query(Supplier).order_by(Supplier.id).first()
            med = Medicine(name_en="No Supplier Med", name_ar="دواء بدون مورد", barcode="NOSUP-1", category="x",
                           dosage_form="Tablet", purchase_price=BOX_COST, selling_price=100.0, min_stock=0,
                           strips_per_box=2, tablets_per_strip=10, active_ingredient="x", strength="1mg")
            db.add(med)
            db.flush()
            # the batch nobody can say came from where: no supplier, past its expiry, still on the shelf
            orphan = MedicineBatch(medicine_id=med.id, branch_id=br.id, supplier_id=None, batch_number="ORPHAN-1",
                                   expiry_date=clock.today() - timedelta(days=5), quantity=BOXES, initial_quantity=BOXES,
                                   purchase_price=BOX_COST, selling_price=100.0, status="active")
            known = MedicineBatch(medicine_id=med.id, branch_id=br.id, supplier_id=sup.id, batch_number="KNOWN-1",
                                  expiry_date=clock.today() - timedelta(days=5), quantity=BOXES, initial_quantity=BOXES,
                                  purchase_price=BOX_COST, selling_price=100.0, status="active")
            db.add_all([orphan, known])
            db.commit()
            cls.med_id, cls.branch_id = med.id, br.id
            cls.orphan_id, cls.known_id, cls.supplier_id = orphan.id, known.id, sup.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login",
                                                         json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _new_orphan(self, number: str) -> int:
        """Its own batch per case: the module shares one database, and one case's disposal must not decide another's."""
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=self.med_id, branch_id=self.branch_id, supplier_id=None, batch_number=number,
                              expiry_date=clock.today() - timedelta(days=5), quantity=BOXES, initial_quantity=BOXES,
                              purchase_price=BOX_COST, selling_price=100.0, status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def _batch(self, batch_id):
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return (b.quantity, b.loose_units or 0, b.status)
        finally:
            db.close()

    def _books(self):
        db = SessionLocal()
        try:
            entries = journal(db, clock.today(), clock.today())
            out = {"1200": 0.0, "6900": 0.0}
            for e in entries:
                for account, debit, credit in e["lines"]:
                    if account in out:
                        out[account] += float(debit) - float(credit)
            return out
        finally:
            db.close()

    def _counts(self, batch_id: int, number: str):
        db = SessionLocal()
        try:
            return (
                db.query(StockMovement).filter(StockMovement.batch_id == batch_id).count(),
                db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == batch_id).count(),
                db.query(Expense).filter(Expense.description.like(f"%{number}%")).count(),
            )
        finally:
            db.close()

    def test_the_return_is_refused_when_the_batch_has_no_supplier(self):
        orphan_id = self._new_orphan("ORPHAN-REFUSED")
        before = self._books()
        r = self.c.post(f"/api/expirations/{orphan_id}/action?action=return_supplier", headers=self.h)
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertIn("batch_no_supplier", str(body), f"the refusal has to name the reason: {body}")
        # and nothing moved: not the shelf, not the books, not a phantom movement
        self.assertEqual(self._batch(orphan_id), (BOXES, 0, "active"),
                         "a refused return must leave the batch exactly as it was")
        self.assertEqual(self._counts(orphan_id, "ORPHAN-REFUSED"), (0, 0, 0),
                         "a refused return must not write a movement, a credit note or an expense")
        self.assertEqual(self._books(), before, "a refused return must not touch the ledger")

    def test_the_disposal_records_the_loss(self):
        orphan_id = self._new_orphan("ORPHAN-DISPOSED")
        before = self._books()
        r = self.c.post(f"/api/expirations/{orphan_id}/action?action=dispose&reason=no supplier", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._batch(orphan_id), (0, 0, "disposed"))
        after = self._books()
        self.assertAlmostEqual(after["6900"] - before["6900"], VALUE, places=2,
                               msg=f"the loss of a batch nobody can return must land in expenses: {before} -> {after}")
        self.assertAlmostEqual(after["1200"] - before["1200"], -VALUE, places=2,
                               msg=f"and the value must leave inventory: {before} -> {after}")
        db = SessionLocal()
        try:
            expense = db.query(Expense).filter(Expense.description.like("%ORPHAN-DISPOSED%")).first()
        finally:
            db.close()
        self.assertIsNotNone(expense, "the disposal has to write the expense row")
        self.assertAlmostEqual(float(expense.amount), VALUE, places=2)

    def test_a_batch_with_a_supplier_still_returns_and_books_a_credit_note(self):
        r = self.c.post(f"/api/expirations/{self.known_id}/action?action=return_supplier&reason=expired", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self._batch(self.known_id), (0, 0, "returned"))
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == self.known_id).first()
        finally:
            db.close()
        self.assertIsNotNone(note, "a real supplier return still books its credit note")
        self.assertAlmostEqual(float(note.amount), VALUE, places=2)


if __name__ == "__main__":
    unittest.main()
