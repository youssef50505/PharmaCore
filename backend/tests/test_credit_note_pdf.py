"""The credit note for stock returned to a supplier has to print, and print the money on its own.

A credit note carries whole boxes in `quantity` and the money in `amount`, and the two are not the same statement:
a note can carry quantity 0 and still owe money for loose tablets that went back. So the document prints the amount
independently of the count, and the count always says what it counts.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cn_pdf_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cn.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SupplierCreditNote  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing.suppliers_service import credit_note_document_rows  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class PrintedCreditNoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = (db.query(Medicine).filter(Medicine.requires_prescription == False).first())  # noqa: E712
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.sup = cls.c.post("/api/suppliers", headers=cls.admin,
                             json={"name_en": "Return Supplier", "name_ar": "مورد المرتجع",
                                   "phone": "01100005555"}).json()
        cls._batches = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def new_batch(self, quantity=10, price=40.0):
        from datetime import date, timedelta
        PrintedCreditNoteTests._batches += 1
        db = SessionLocal()
        try:
            batch = MedicineBatch(
                medicine_id=self.med_id, supplier_id=self.sup["id"], branch_id=1,
                batch_number=f"CNB-{PrintedCreditNoteTests._batches}", quantity=quantity,
                purchase_price=price, expiry_date=date.today() + timedelta(days=300), status="active",
            )
            db.add(batch)
            db.commit()
            return batch.id
        finally:
            db.close()

    def note(self, quantity=3, price=40.0):
        batch_id = self.new_batch(quantity=max(quantity, 1) + 5, price=price)
        r = self.c.post(f"/api/suppliers/{self.sup['id']}/returns", headers=self.admin,
                        json={"batch_id": batch_id, "quantity": quantity, "reason": "damaged in transit"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            cn = db.query(SupplierCreditNote).order_by(SupplierCreditNote.id.desc()).first()
            cn.medicine = db.get(Medicine, cn.medicine_id) if cn.medicine_id else None
            cn.batch = db.get(MedicineBatch, cn.batch_id) if cn.batch_id else None
            return cn
        finally:
            db.close()

    def test_the_printed_count_says_boxes(self):
        cn = self.note(quantity=3)
        rows = credit_note_document_rows(cn, "en")
        self.assertIn("3 boxes", [row[2] for row in rows], rows)

    def test_the_amount_is_printed_even_when_the_count_is_zero(self):
        """A note for loose tablets can carry quantity 0 with money on it: the amount is its own statement."""
        cn = self.note(quantity=3)
        db = SessionLocal()
        try:
            row = db.query(SupplierCreditNote).filter(SupplierCreditNote.id == cn.id).first()
            row.quantity = 0
            db.commit()
            db.refresh(row)
            rows = credit_note_document_rows(row, "ar")
            amounts = [r[3] for r in rows]
            self.assertIn("١٢٠.٠٠", amounts, rows)
            self.assertIn("٠ علبة", [r[2] for r in rows], rows)
        finally:
            db.close()

    def test_a_note_that_deducted_nothing_says_so_instead_of_zero(self):
        """No balance due means the whole credit stays unapplied: 0.00 would read as settled."""
        cn = self.note(quantity=3)
        rows = credit_note_document_rows(cn, "ar")
        self.assertEqual(rows[0][4], "لسه ما اتخصمش", rows)
        rows_en = credit_note_document_rows(cn, "en")
        self.assertEqual(rows_en[0][4], "not applied yet", rows_en)

    def test_a_note_that_was_deducted_prints_the_amount(self):
        from app.models import Supplier
        db = SessionLocal()
        try:
            sup = db.get(Supplier, self.sup["id"])
            sup.balance_due = 500.0
            db.commit()
        finally:
            db.close()
        cn = self.note(quantity=3)  # 120.00 off a 500.00 balance
        rows = credit_note_document_rows(cn, "en")
        self.assertEqual(rows[0][4], "120.00", rows)
        db = SessionLocal()
        try:
            sup = db.get(Supplier, self.sup["id"])
            sup.balance_due = 0.0
            db.commit()
        finally:
            db.close()

    def test_the_printed_amount_is_the_stored_amount(self):
        cn = self.note(quantity=3, price=40.0)  # 120.00
        self.assertEqual(Decimal(str(cn.amount)), Decimal("120.00"))
        rows = credit_note_document_rows(cn, "en")
        self.assertIn("120.00", [r[3] for r in rows], rows)

    def test_the_note_downloads_as_a_pdf(self):
        cn = self.note(quantity=2)
        r = self.c.get(f"/api/suppliers/{self.sup['id']}/credit-notes/{cn.id}/pdf", headers=self.admin,
                       params={"lang": "ar"})
        self.assertEqual(r.status_code, 200, r.text[:400])
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])

    def test_an_unknown_note_is_not_found(self):
        r = self.c.get(f"/api/suppliers/{self.sup['id']}/credit-notes/999999/pdf", headers=self.admin)
        self.assertEqual(r.status_code, 404, r.text[:200])


if __name__ == "__main__":
    unittest.main()
