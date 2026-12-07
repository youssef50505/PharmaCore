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
            self.assertIn("١٢٠٫٠٠", amounts, rows)
            self.assertIn("٠ علبة", [r[2] for r in rows], rows)
        finally:
            db.close()

    def test_a_note_that_deducted_nothing_says_so_instead_of_zero(self):
        """No balance due means the whole credit stays unapplied: 0.00 would read as settled."""
        cn = self.note(quantity=3)
        rows = credit_note_document_rows(cn, "ar")
        # the applied figure is the last column: the VAT line sits between it and the credit (#1878)
        self.assertEqual(rows[0][-1], "لسه ما اتخصمش", rows)
        self.assertEqual(rows[0][4], "٠٫٠٠", f"a note with no order behind it carries no VAT: {rows}")
        rows_en = credit_note_document_rows(cn, "en")
        self.assertEqual(rows_en[0][-1], "not applied yet", rows_en)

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
        self.assertEqual(rows[0][-1], "120.00", rows)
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

    def test_the_note_prints_the_branch_the_stock_came_from(self):
        """The credit note belongs to the branch whose stock went back, not to whoever pressed download: the admin
        sits in the main branch, and the paper has to name the branch the supplier actually delivered to."""
        from datetime import date, timedelta
        from app.models import Branch
        from app.modules.purchasing import suppliers_service

        db = SessionLocal()
        try:
            source = db.query(Branch).filter(Branch.name_en == "Maadi Branch").first()
            self.assertIsNotNone(source, "the seed has a second branch to test with")
            batch = MedicineBatch(
                medicine_id=self.med_id, supplier_id=self.sup["id"], branch_id=source.id,
                batch_number="CN-BRANCH-1", quantity=10, purchase_price=40.0,
                expiry_date=date.today() + timedelta(days=300), status="active",
            )
            db.add(batch)
            db.commit()
            batch_id = batch.id
        finally:
            db.close()
        r = self.c.post(f"/api/suppliers/{self.sup['id']}/returns", headers=self.admin,
                        json={"batch_id": batch_id, "quantity": 2, "reason": "damaged in transit"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            cn_id = db.query(SupplierCreditNote).order_by(SupplierCreditNote.id.desc()).first().id
        finally:
            db.close()

        seen = {}
        real = suppliers_service.build_pdf_report

        def spy(title, subtitle, headers, rows, lang="en", **extra):
            seen.update(extra)
            return real(title, subtitle, headers, rows, lang=lang, **extra)

        suppliers_service.build_pdf_report = spy
        try:
            r = self.c.get(f"/api/suppliers/{self.sup['id']}/credit-notes/{cn_id}/pdf", headers=self.admin,
                           params={"lang": "en"})
        finally:
            suppliers_service.build_pdf_report = real
        self.assertEqual(r.status_code, 200, r.text[:300])
        values = [value for _label, value in (seen.get("identity") or [])]
        self.assertIn("18 Road 9, Maadi, Cairo", values,
                      f"the note has to name the branch the stock came from: {values}")
        self.assertNotIn("42 Abbas El-Akkad St., Nasr City, Cairo", values,
                         f"and not the branch of the user who printed it: {values}")

    def test_an_unknown_note_is_not_found(self):
        r = self.c.get(f"/api/suppliers/{self.sup['id']}/credit-notes/999999/pdf", headers=self.admin)
        self.assertEqual(r.status_code, 404, r.text[:200])


    def packed_medicine(self, strips=2, per_strip=10):
        """A medicine whose box is strips x per_strip tablets, so one tablet's price is exact."""
        PrintedCreditNoteTests._batches += 1
        tag = f"CNU-{PrintedCreditNoteTests._batches}"
        db = SessionLocal()
        try:
            med = Medicine(name_en=f"Packed {tag}", name_ar="علبة", barcode=tag, category="x",
                           dosage_form="Tablet", purchase_price=100.0, selling_price=150.0, min_stock=1,
                           strips_per_box=strips, tablets_per_strip=per_strip)
            db.add(med)
            db.commit()
            db.refresh(med)
            return med.id
        finally:
            db.close()

    def return_of(self, quantity, unit, boxes=2, price=100.0):
        """A batch of `boxes` boxes at `price` a box, and a return of `quantity` of `unit` out of it."""
        from datetime import date, timedelta
        med_id = self.packed_medicine()
        PrintedCreditNoteTests._batches += 1
        db = SessionLocal()
        try:
            batch = MedicineBatch(
                medicine_id=med_id, supplier_id=self.sup["id"], branch_id=1,
                batch_number=f"CNU-B{PrintedCreditNoteTests._batches}", quantity=boxes, purchase_price=price,
                expiry_date=date.today() + timedelta(days=300), status="active",
            )
            db.add(batch)
            db.commit()
            batch_id = batch.id
        finally:
            db.close()
        r = self.c.post(f"/api/suppliers/{self.sup['id']}/returns", headers=self.admin,
                        json={"batch_id": batch_id, "quantity": quantity, "unit": unit,
                              "reason": "damaged in transit"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            cn = db.query(SupplierCreditNote).order_by(SupplierCreditNote.id.desc()).first()
            return {"id": cn.id, "amount": float(cn.amount), "quantity": cn.quantity, "unit": cn.unit}
        finally:
            db.close()

    def printed(self, note_id, lang):
        """The quantity cell the PDF is built from, captured on the real download route.

        The note's own columns are not the document: this defect was a correct `unit` column under a document
        that still printed boxes. The cells are read where the document hands them to the renderer, because the
        PDF's subsetted font holds glyph ids rather than text.
        """
        import app.modules.purchasing.suppliers_service as service
        seen = {}
        real = service.build_pdf_report

        # the spy has to accept what the caller passes now: the identity block and the period line (P2)
        def spy(title, subtitle, headers, rows, lang="en", **extra):
            seen["title"] = title
            seen["headers"] = list(headers)
            seen["rows"] = [list(row) for row in rows]
            seen["identity"] = extra.get("identity")
            seen["period"] = extra.get("period")
            return real(title, subtitle, headers, rows, lang=lang, **extra)

        service.build_pdf_report = spy
        try:
            r = self.c.get(f"/api/suppliers/{self.sup['id']}/credit-notes/{note_id}/pdf", headers=self.admin,
                           params={"lang": lang})
        finally:
            service.build_pdf_report = real
        self.assertEqual(r.status_code, 200, r.text[:400])
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        self.assertGreater(len(r.content), 1000, "the download is not a rendered document")
        self.assertTrue(seen, "the PDF was never built")
        self.last_seen = seen
        return seen["rows"][0]

    def test_the_credit_note_carries_the_pharmacy_identity_and_a_period(self):
        """P2: the note goes to a supplier, so the page says who issued it and when, and leaves a line to sign.

        The identity comes from `shared.pdf.pharmacy_identity` (the e-receipt's own block plus the phone), and the period
        is the note's date, so the supplier is not handed a page that could have come from any pharmacy.
        """
        note = self.return_of(25, "tablet")
        self.printed(note["id"], "ar")
        identity = dict(self.last_seen["identity"] or [])
        self.assertTrue(identity, "the credit note printed no pharmacy identity")
        self.assertEqual(identity.get("البائع"), "صيدلية فارما كور للعناية الدوائية")
        self.assertIn("التليفون", identity)
        self.assertEqual(len(self.last_seen["period"] or ()), 2)
        self.assertTrue(self.last_seen["period"][0], "the credit note printed no date")

    def test_a_tablet_return_prints_tablets_not_boxes(self):
        """25 tablets at 100.00 a box of 20 is 125.00, and the line must say tablets against it."""
        note = self.return_of(25, "tablet")
        self.assertEqual(note["amount"], 125.0)
        row = self.printed(note["id"], "en")
        self.assertEqual(row[2], "25 tablets", row)
        self.assertEqual(row[3], "125.00", row)

    def test_a_tablet_return_prints_tablets_in_arabic(self):
        note = self.return_of(25, "tablet")
        row = self.printed(note["id"], "ar")
        self.assertEqual(row[2], "٢٥ قرص", row)
        self.assertEqual(row[3], "١٢٥٫٠٠", row)

    def test_a_single_tablet_prints_one_tablet(self):
        note = self.return_of(1, "tablet")
        row = self.printed(note["id"], "en")
        self.assertEqual(row[2], "1 tablet", row)

    def test_a_box_return_still_prints_boxes(self):
        note = self.return_of(3, "box", boxes=5)
        row = self.printed(note["id"], "en")
        self.assertEqual(row[2], "3 boxes", row)
        self.assertEqual(row[3], "300.00", row)
        row_ar = self.printed(note["id"], "ar")
        self.assertEqual(row_ar[2], "٣ علبة", row_ar)


if __name__ == "__main__":
    unittest.main()
