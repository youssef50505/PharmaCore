"""A lot returned to a supplier the batch never named still reaches the books (#2398).

The expiry screen sends an expired lot back to its supplier. When the batch carries no supplier, no credit note is
written (there is nobody to credit), and the movement `return_supplier` was in neither the loss list nor the gain list,
so the shelf went down and 1200 stayed where it was: 500.00 out of the shelf, nothing in the books, in the measured
case. The rule is the one #2299 states from the other direction - what the stored movement did to the shelf, the books
follow - and the two references something else already books (a supplier credit note, a cancelled order) are skipped
so nothing is counted twice.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rs2398_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, Expense, Medicine, MedicineBatch, PurchaseOrderItem, Sale,  # noqa: E402
                        SaleItem, SaleReturn, StockMovement, Supplier, SupplierCreditNote, User)
from app.modules.platform.seed import seed_database  # noqa: E402


class SupplierReturnNoSupplier2398(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            for model in (SaleItem, SaleReturn, Sale, Expense, StockMovement):
                db.query(model).delete()
            db.query(PurchaseOrderItem).delete()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            cls.med = Medicine(name_en="RS-2398", name_ar="صنف", barcode="RS-2398", purchase_price=50,
                               selling_price=68, min_stock=0, egs_tax_code="EG-200002-02",
                               strips_per_box=2, tablets_per_strip=10)
            db.add(cls.med)
            db.flush()
            cls.med_id = cls.med.id
            sup = Supplier(name_en="RS 2398 Supplier", name_ar="مورد")
            db.add(sup)
            db.flush()
            cls.supplier_id = sup.id
            expired = clock.today() - timedelta(days=1)
            cls.no_supplier = MedicineBatch(medicine_id=cls.med_id, branch_id=cls.branch, batch_number="RS-2398-NONE",
                                            quantity=10, initial_quantity=10, purchase_price=50, selling_price=68,
                                            expiry_date=expired, status="active")
            cls.with_supplier = MedicineBatch(medicine_id=cls.med_id, branch_id=cls.branch, supplier_id=cls.supplier_id,
                                              batch_number="RS-2398-SUP", quantity=10, initial_quantity=10,
                                              purchase_price=50, selling_price=68, expiry_date=expired, status="active")
            db.add_all([cls.no_supplier, cls.with_supplier])
            db.flush()
            cls.none_id, cls.sup_id = cls.no_supplier.id, cls.with_supplier.id
            cls.admin_name = db.query(User).filter(User.username == "admin").first().full_name_en
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def books(self):
        day = clock.today().isoformat()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h).json()
        self.assertTrue(tb["balanced"])
        return {a["code"]: a for a in tb["accounts"]}

    def amount(self, accounts, code, side):
        return Decimal(str(accounts.get(code, {}).get(side, 0)))

    def memos(self):
        day = clock.today().isoformat()
        j = self.c.get(f"/api/ledger/journal?date_from={day}&date_to={day}", headers=self.h).json()
        return [e["memo"] for e in j["entries"]]

    def return_to_supplier(self, batch_id):
        return self.c.post(f"/api/expirations/{batch_id}/action", headers=self.h,
                           params={"action": "return_supplier", "reason": "expired"})

    def test_a_lot_returned_to_a_supplier_the_batch_never_named_is_refused_and_books_nothing(self):
        """Was: ten boxes at 50.00 left the shelf with no credit note behind them and 6900 took the 500.00 as a loss,
        so the loss was answerable. Now the return is refused before anything is written (#1787) and the way out is
        dispose, which books the loss itself. On a refusal nothing may leave the shelf and no book may move."""
        before = self.books()
        with SessionLocal() as db:
            notes_before = db.query(SupplierCreditNote).count()
        r = self.return_to_supplier(self.none_id)
        self.assertEqual(400, r.status_code, r.text)
        self.assertEqual("batch_has_no_supplier", r.json()["code"])
        after = self.books()
        self.assertEqual(Decimal("0"), self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"))
        self.assertEqual(Decimal("0"), self.amount(after, "6900", "debit") - self.amount(before, "6900", "debit"))
        with SessionLocal() as db:
            self.assertEqual(notes_before, db.query(SupplierCreditNote).count(),
                             "no credit note for a supplier that does not exist")
            b = db.query(MedicineBatch).filter(MedicineBatch.id == self.none_id).first()
            self.assertEqual((10, "active"), (b.quantity, b.status), "the shelf and the lot's status are untouched")

    def test_a_lot_returned_to_its_supplier_is_booked_once(self):
        """The credit note books it; the loss line must not book the same 500.00 a second time."""
        before = self.books()
        r = self.return_to_supplier(self.sup_id)
        self.assertEqual(200, r.status_code, r.text)
        after = self.books()
        with SessionLocal() as db:
            notes = db.query(SupplierCreditNote).count()
        self.assertEqual(1, notes)
        self.assertEqual(Decimal("-500.00"),
                         self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"))
        self.assertEqual(self.amount(after, "6900", "debit"), self.amount(before, "6900", "debit"))


if __name__ == "__main__":
    unittest.main()
