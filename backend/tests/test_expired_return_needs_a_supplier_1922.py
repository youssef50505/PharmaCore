"""An expired lot goes back to a supplier, and the return asks who that is (#1922).

A batch with no supplier used to be emptied by `return_supplier` and booked nowhere: no credit note, no expense, no
entry on any payable, and a stock movement with no reference. The shelf went to zero and the value left the reports
with it. The action now asks which supplier the lot came from - the answer is written on the lot, so the same blank
does not have to be filled twice - and a lot that belongs to a different supplier is still refused.

Red before: the refusal is a 400 `supplier_required` where the base cleared the row and returned 200, the chosen
supplier is written on the batch and the credit note is booked where the base booked nothing, and the supplier page
takes a lot with no supplier where the base answered `batch_wrong_supplier`.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_1922_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'x.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Expense, Medicine, MedicineBatch, StockMovement, Supplier, SupplierCreditNote,
)
from app.modules.platform.seed import seed_database  # noqa: E402


class ExpiredReturnNeedsASupplier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Return Med", name_ar="دواء مرتجع", barcode="RET-1922",
                           purchase_price=50, selling_price=60)
            db.add(med)
            db.flush()
            cls.med_id = med.id
            first = Supplier(name_en="Alpha Supplier", name_ar="مورد ألفا", balance_due=500)
            second = Supplier(name_en="Beta Supplier", name_ar="مورد بيتا", balance_due=500)
            db.add_all([first, second])
            db.commit()
            cls.sup_a, cls.sup_b = first.id, second.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def lot(self, number: str, qty: int = 4, supplier_id=None) -> int:
        """An expired lot of four boxes at 50.00 (200.00), with the supplier the test gives it."""
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=self.med_id, branch_id=1, batch_number=number,
                              expiry_date=clock.today() - timedelta(days=1), quantity=qty, initial_quantity=qty,
                              purchase_price=50, selling_price=60, status="active", supplier_id=supplier_id)
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def shelf(self, batch_id: int) -> dict:
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return {"quantity": b.quantity, "status": b.status, "supplier_id": b.supplier_id}
        finally:
            db.close()

    def money_rows(self, batch_id: int, batch_number: str) -> dict:
        db = SessionLocal()
        try:
            return {
                "credit_notes": db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == batch_id).count(),
                "movements": db.query(StockMovement).filter(StockMovement.batch_id == batch_id).count(),
                "expenses": db.query(Expense).filter(Expense.description.like(f"%{batch_number}%")).count(),
            }
        finally:
            db.close()

    def act(self, batch_id: int, action: str = "return_supplier", supplier_id=None):
        url = f"/api/expirations/{batch_id}/action?action={action}"
        if supplier_id is not None:
            url += f"&supplier_id={supplier_id}"
        return self.c.post(url, headers=self.h)

    def test_a_return_with_no_supplier_is_refused_and_the_shelf_is_untouched(self):
        """The base answered 200 here: four boxes gone, 200.00 of stock in no report at all."""
        bid = self.lot("NOSUP-1")
        r = self.act(bid)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "supplier_required"), r.text)
        self.assertEqual(self.shelf(bid), {"quantity": 4, "status": "active", "supplier_id": None})
        rows = self.money_rows(bid, "NOSUP-1")
        self.assertEqual((rows["credit_notes"], rows["movements"], rows["expenses"]), (0, 0, 0), rows)

    def test_the_chosen_supplier_is_written_on_the_lot_and_the_credit_note_is_booked(self):
        bid = self.lot("NOSUP-2")
        r = self.act(bid, supplier_id=self.sup_a)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.shelf(bid), {"quantity": 0, "status": "returned", "supplier_id": self.sup_a})
        db = SessionLocal()
        try:
            note = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == bid).one()
            self.assertEqual(float(note.amount), 200.0)
            self.assertEqual(note.supplier_id, self.sup_a)
            movement = db.query(StockMovement).filter(StockMovement.batch_id == bid).one()
            self.assertEqual(movement.reference_type, "SUPPLIER_RETURN")
            self.assertEqual(movement.reference_id, self.sup_a)
            self.assertEqual(float(db.get(Supplier, self.sup_a).balance_due), 300.0)
        finally:
            db.close()

    def test_a_lot_that_belongs_to_another_supplier_is_still_refused(self):
        """The guard's real job: the stock is someone else's, and naming a different supplier must not move it."""
        bid = self.lot("OTHER-1", supplier_id=self.sup_a)
        r = self.act(bid, supplier_id=self.sup_b)
        self.assertEqual((r.status_code, r.json().get("code")), (400, "batch_wrong_supplier"), r.text)
        self.assertEqual(self.shelf(bid), {"quantity": 4, "status": "active", "supplier_id": self.sup_a})
        self.assertEqual(self.money_rows(bid, "OTHER-1")["credit_notes"], 0)

    def test_the_supplier_page_takes_a_lot_with_no_supplier_and_records_who_it_came_from(self):
        bid = self.lot("NOSUP-3", qty=2)
        r = self.c.post(f"/api/suppliers/{self.sup_b}/returns", headers=self.h,
                        json={"batch_id": bid, "quantity": 2, "reason": "expired"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.shelf(bid)["supplier_id"], self.sup_b)
        self.assertEqual(self.shelf(bid)["quantity"], 0)

    def test_the_page_can_list_the_suppliers_it_may_name(self):
        r = self.c.get("/api/expirations/suppliers", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        ids = [row["id"] for row in r.json()]
        self.assertIn(self.sup_a, ids)
        self.assertIn(self.sup_b, ids)
        self.assertTrue(all({"id", "name_en", "name_ar"} <= set(row) for row in r.json()))
