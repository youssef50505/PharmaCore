"""A printed document keeps the identity it was issued under (#2245, #2462).

Measured before the fix: a sale printed "Tax registration: EG-774-552-901", the setting changed to EG-999-888-777,
and the same sale reprinted under the new number. One invoice, two companies. A supplier credit note carried no
identity of its own and reprinted the same way.

The proof is the identity the route hands the paper: the settings dict the builder is given, captured at the call,
and the shop line drawn from it. A document issued before the row was stored prints today's settings and carries the
sentence that says so, because a reprint that silently shows today's identity is the defect.

Isolated temporary SQLite. One sale of 2 boxes at 33.33 (66.66) and one credit note of 3 boxes at 40.00 (120.00).
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_frozen_identity_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'identity.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, DocumentIdentity, Medicine, MedicineBatch, Shift, ShiftMember, SupplierCreditNote, SystemSetting,
)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos import sales_service  # noqa: E402
from app.modules.purchasing import suppliers_service  # noqa: E402
from app.shared.document_identity import (  # noqa: E402
    IDENTITY_NOT_FROZEN_NOTE, IDENTITY_NOT_FROZEN_NOTE_AR, SALE_RECEIPT, SUPPLIER_CREDIT_NOTE, document_identity,
)
from app.shared.pdf import _shop_line  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class FrozenDocumentIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = (db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                             Medicine.controlled_class == "", Medicine.is_active == True).first())  # noqa: E712
            med.selling_price = 33.33
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        sup = cls.c.post("/api/suppliers", headers=cls.admin,
                         json={"name_en": "Return Supplier", "name_ar": "مورد المرتجع", "phone": "01100005555"}).json()
        cls.sup_id = sup["id"]
        cls._batches = 0
        cls.set_settings(pharmacy_name_en="Care Pharmacy", pharmacy_name_ar="صيدلية العناية",
                         tax_number="EG-774-552-901", phone="19011")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def set_settings(cls, **kv):
        db = SessionLocal()
        try:
            for key, value in kv.items():
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                if row is None:
                    db.add(SystemSetting(key=key, value=value))
                else:
                    row.value = value
            db.commit()
        finally:
            db.close()

    def setUp(self):
        # every test starts from the identity the shop had when the class was set up
        self.set_settings(pharmacy_name_en="Care Pharmacy", pharmacy_name_ar="صيدلية العناية",
                          tax_number="EG-774-552-901", phone="19011")

    # ---- helpers -------------------------------------------------------------------------------------------

    def sale(self, quantity=2):
        """2 boxes at 33.33 = 66.66, paid 200.00."""
        self.c.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0}, headers=self.admin)
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 200.0, "tax_rate": 14,
            "items": [{"medicine_id": self.med_id, "quantity": quantity}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def credit_note(self, quantity=3, price=40.0):
        """3 boxes at 40.00 = 120.00 off the supplier."""
        FrozenDocumentIdentityTests._batches += 1
        db = SessionLocal()
        try:
            batch = MedicineBatch(
                medicine_id=self.med_id, supplier_id=self.sup_id, branch_id=1,
                batch_number=f"FID-{FrozenDocumentIdentityTests._batches}", quantity=quantity + 5,
                purchase_price=price, expiry_date=date.today() + timedelta(days=300), status="active",
            )
            db.add(batch)
            db.commit()
            batch_id = batch.id
        finally:
            db.close()
        r = self.c.post(f"/api/suppliers/{self.sup_id}/returns", headers=self.admin,
                        json={"batch_id": batch_id, "quantity": quantity, "reason": "damaged in transit"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            return db.query(SupplierCreditNote).order_by(SupplierCreditNote.id.desc()).first().id
        finally:
            db.close()

    def receipt_identity(self, sale_id, lang="en"):
        """(settings, identity_note) the sale receipt route hands the paper, captured at the builder call."""
        real = sales_service.build_sale_receipt_pdf
        with mock.patch.object(sales_service, "build_sale_receipt_pdf", wraps=real) as call:
            r = self.c.get(f"/api/sales/{sale_id}/receipt/pdf", headers=self.admin, params={"lang": lang})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(r.content.startswith(b"%PDF"), "the route still returns a PDF")
        args, kwargs = call.call_args
        return args[1], kwargs.get("identity_note", "")

    def credit_note_identity(self, credit_id):
        """(settings, identity_note) the credit note route hands the paper, captured at the identity call."""
        real = suppliers_service.shop_identity_extra
        with mock.patch.object(suppliers_service, "shop_identity_extra", wraps=real) as call:
            r = self.c.get(f"/api/suppliers/{self.sup_id}/credit-notes/{credit_id}/pdf", headers=self.admin,
                           params={"lang": "en"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(r.content.startswith(b"%PDF"), "the route still returns a PDF")
        args, kwargs = call.call_args
        return args[0], kwargs.get("identity_note", "")

    def drop_identity(self, document_type, document_id):
        """A document issued before the table existed: it has no frozen row and none can be recovered."""
        db = SessionLocal()
        try:
            db.query(DocumentIdentity).filter(DocumentIdentity.document_type == document_type,
                                              DocumentIdentity.document_id == document_id).delete()
            db.commit()
        finally:
            db.close()

    # ---- the sale receipt (#2245) --------------------------------------------------------------------------

    def test_the_sale_receipt_keeps_the_identity_it_was_issued_with(self):
        sale_id = self.sale()
        settings, note = self.receipt_identity(sale_id)
        self.assertEqual(settings["tax_number"], "EG-774-552-901")
        self.assertEqual(settings["pharmacy_name_en"], "Care Pharmacy")
        self.assertEqual(settings["phone"], "19011")
        self.assertEqual(note, "", "a sale that froze its identity says nothing about a live one")

        # the owner changes the shop's identity after the sale was handed over
        self.set_settings(tax_number="EG-999-888-777", pharmacy_name_en="Another Pharmacy", phone="19999")

        settings, note = self.receipt_identity(sale_id)
        self.assertEqual(settings["tax_number"], "EG-774-552-901", "the reprint keeps the number the paper was issued with")
        self.assertEqual(settings["pharmacy_name_en"], "Care Pharmacy")
        self.assertEqual(settings["phone"], "19011")
        self.assertNotIn("EG-999-888-777", str(settings))
        self.assertNotIn("Another Pharmacy", str(settings))
        self.assertEqual(note, "")

    def test_the_printed_shop_line_carries_the_frozen_number(self):
        sale_id = self.sale()
        self.set_settings(tax_number="EG-999-888-777")
        settings, _note = self.receipt_identity(sale_id)
        line = _shop_line(settings, False, "Helvetica", "Helvetica-Bold", 0)
        self.assertEqual([p.text for p in line], ["Tax registration: EG-774-552-901 | Phone: 19011"])

    def test_a_field_the_shop_had_empty_stays_empty_on_a_reprint(self):
        """The row wins even when it is empty: the paper was issued with no phone, so a reprint has no phone."""
        self.set_settings(phone="")
        sale_id = self.sale()
        self.set_settings(phone="19999")
        settings, _note = self.receipt_identity(sale_id)
        self.assertEqual(settings["phone"], "")
        line = _shop_line(settings, False, "Helvetica", "Helvetica-Bold", 0)
        self.assertEqual([p.text for p in line], ["Tax registration: EG-774-552-901"])

    def test_a_sale_from_before_the_table_prints_today_identity_and_says_so(self):
        sale_id = self.sale()
        self.drop_identity(SALE_RECEIPT, sale_id)
        self.set_settings(tax_number="EG-999-888-777")
        settings, note = self.receipt_identity(sale_id)
        self.assertEqual(settings["tax_number"], "EG-999-888-777", "nothing was frozen, so the live number prints")
        self.assertEqual(note, IDENTITY_NOT_FROZEN_NOTE)
        self.assertEqual(note, "Identity not frozen at issue: printed from current settings.")

    def test_the_unfrozen_sentence_is_arabic_on_an_arabic_paper(self):
        """A note only a reader of English understands is half a note: the Arabic slip says it in Arabic."""
        sale_id = self.sale()
        self.drop_identity(SALE_RECEIPT, sale_id)
        _settings, note_en = self.receipt_identity(sale_id)
        self.assertEqual(note_en, IDENTITY_NOT_FROZEN_NOTE)
        _settings, note_ar = self.receipt_identity(sale_id, lang="ar")
        self.assertEqual(note_ar, IDENTITY_NOT_FROZEN_NOTE_AR)
        self.assertNotRegex(note_ar, r"[A-Za-z]", "the Arabic paper carries an Arabic sentence, not the English one")

    def test_the_frozen_row_holds_the_branch_identity_the_document_used(self):
        sale_id = self.sale()
        db = SessionLocal()
        try:
            row = document_identity(db, SALE_RECEIPT, sale_id)
            self.assertIsNotNone(row, "the sale froze its identity in the same transaction")
            branch = db.get(Branch, 1)
            self.assertEqual(row.tax_number, "EG-774-552-901")
            # the RIN is the digits of the tax number when no eta_rin is set: what the submission sends as seller.rin
            self.assertEqual(row.eta_rin, "774552901")
            self.assertEqual(row.activity_code, "4772")
            self.assertEqual(row.branch_street, (branch.address or "").strip())
            self.assertEqual(row.shop_name_en, "Care Pharmacy")
        finally:
            db.close()

    # ---- the supplier credit note (#2462) ------------------------------------------------------------------

    def test_the_credit_note_keeps_the_identity_it_was_issued_with(self):
        credit_id = self.credit_note()  # 3 boxes at 40.00 = 120.00
        settings, note = self.credit_note_identity(credit_id)
        self.assertEqual(settings["tax_number"], "EG-774-552-901")
        self.assertEqual(settings["pharmacy_name_en"], "Care Pharmacy")
        self.assertEqual(note, "")

        self.set_settings(tax_number="EG-999-888-777", pharmacy_name_en="Another Pharmacy", phone="19999")

        settings, note = self.credit_note_identity(credit_id)
        self.assertEqual(settings["tax_number"], "EG-774-552-901", "the supplier's copy keeps the number it was issued with")
        self.assertEqual(settings["pharmacy_name_en"], "Care Pharmacy")
        self.assertEqual(settings["phone"], "19011")
        self.assertEqual(note, "")

    def test_a_credit_note_from_before_the_table_prints_today_identity_and_says_so(self):
        credit_id = self.credit_note()
        self.drop_identity(SUPPLIER_CREDIT_NOTE, credit_id)
        self.set_settings(tax_number="EG-999-888-777")
        settings, note = self.credit_note_identity(credit_id)
        self.assertEqual(settings["tax_number"], "EG-999-888-777")
        self.assertEqual(note, "Identity not frozen at issue: printed from current settings.")


if __name__ == "__main__":
    unittest.main()
