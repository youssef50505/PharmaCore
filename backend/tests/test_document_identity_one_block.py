"""One identity block, printed by every document that leaves the building.

The pharmacy's name, address, registration number, branch code and phone were drifting across documents: the purchase
order named the buyer, the credit note named whoever printed it, the statement named the branch of the user. They are
now one function (shared.pdf.pharmacy_identity), and this test prints all three documents for the same branch and
settings and compares the blocks row for row: if two of them ever disagree again, this goes red.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_one_block_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'b.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Customer, Medicine, MedicineBatch, PurchaseOrder, PurchaseOrderItem, Supplier, SystemSetting, User,
)
from app.modules.customers import account_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.purchasing import purchases_service, suppliers_service  # noqa: E402
from app.shared.pdf import pharmacy_identity  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class OneIdentityBlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.med_id = db.query(Medicine).first().id
            sup = db.query(Supplier).first()
            sup.address = "9 Nile Corniche, Cairo"
            sup.phone = "0223456789"
            cls.sup_id = sup.id
            cls.admin = db.query(User).filter(User.username == "admin").first()
            cls.admin_id = cls.admin.id
            cls.branch_id = cls.admin.branch_id
            for key, value in {
                "pharmacy_name_ar": "صيدلية النور", "pharmacy_name_en": "Al Nour Pharmacy",
                "tax_number": "774552901", "phone": "064 391 2288",
                f"eta_branch_street_{cls.branch_id}": "12 El Geish St.",
                f"eta_branch_building_{cls.branch_id}": "Building 4",
                f"eta_branch_region_city_{cls.branch_id}": "Ismailia",
                f"eta_branch_governorate_{cls.branch_id}": "Ismailia",
                f"eta_branch_code_{cls.branch_id}": "0",
            }.items():
                row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                if row:
                    row.value = value
                else:
                    db.add(SystemSetting(key=key, value=value))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def capture(self, module, call):
        """Run a document build and keep the identity it printed."""
        seen = {}
        real = module.build_pdf_report

        def spy(title, subtitle, headers, rows, lang="en", **extra):
            seen.update(extra, lang=lang)
            return real(title, subtitle, headers, rows, lang=lang, **extra)

        module.build_pdf_report = spy
        try:
            call()
        finally:
            module.build_pdf_report = real
        return list(seen.get("identity") or [])

    def purchase_order_block(self):
        type(self)._pos = getattr(type(self), "_pos", 0) + 1
        db = SessionLocal()
        try:
            po = PurchaseOrder(po_number=f"PO-BLOCK-{type(self)._pos}", supplier_id=self.sup_id, branch_id=self.branch_id,
                               order_date=date(2026, 12, 7), expected_date=date(2026, 12, 10),
                               status="pending", created_by=self.admin_id, total_amount=120.0)
            db.add(po)
            db.flush()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=self.med_id, quantity_ordered=12,
                                     quantity_received=0, unit_cost=10.0))
            db.commit()
            po_id = po.id
            admin = db.get(User, self.admin_id)
            rows = self.capture(purchases_service, lambda: purchases_service.download_purchase_order_pdf(
                po_id, "en", db, admin))
        finally:
            db.close()
        # the buyer's block ends where the supplier's starts, at the empty row that draws the hairline
        out = []
        for row in rows:
            if tuple(row) == ("", ""):
                break
            out.append(tuple(row))
        return out

    def credit_note_block(self):
        type(self)._notes = getattr(type(self), "_notes", 0) + 1
        db = SessionLocal()
        try:
            batch = MedicineBatch(medicine_id=self.med_id, supplier_id=self.sup_id, branch_id=self.branch_id,
                                  batch_number=f"BLOCK-CN-{type(self)._notes}", quantity=10, purchase_price=40.0,
                                  expiry_date=date.today() + timedelta(days=300), status="active")
            db.add(batch)
            db.commit()
            batch_id = batch.id
        finally:
            db.close()
        r = self.c.post(f"/api/suppliers/{self.sup_id}/returns", headers=self.h,
                        json={"batch_id": batch_id, "quantity": 2, "reason": "damaged in transit"})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            from app.models import SupplierCreditNote
            note = db.query(SupplierCreditNote).order_by(SupplierCreditNote.id.desc()).first()
            admin = db.get(User, self.admin_id)
            rows = self.capture(suppliers_service, lambda: suppliers_service.download_credit_note_pdf(
                self.sup_id, note.id, "en", db, admin))
        finally:
            db.close()
        return [tuple(row) for row in rows]

    def statement_block(self):
        db = SessionLocal()
        try:
            cust = db.query(Customer).first()
            admin = db.get(User, self.admin_id)
            rows = self.capture(account_service, lambda: account_service.statement_pdf(
                db, cust.id, None, None, "en", admin))
        finally:
            db.close()
        return [tuple(row) for row in rows]

    def test_the_three_documents_print_the_same_buyer(self):
        po = self.purchase_order_block()
        note = self.credit_note_block()
        statement = self.statement_block()
        self.assertTrue(po and note and statement, f"a document printed no identity: {po} {note} {statement}")
        self.assertEqual(po, note, f"the order and the credit note disagree on the buyer:\n{po}\n{note}")
        self.assertEqual(po, statement, f"the order and the statement disagree on the buyer:\n{po}\n{statement}")

    def test_the_block_is_the_shared_function(self):
        db = SessionLocal()
        try:
            admin = db.get(User, self.admin_id)
            branch = admin.branch
            settings = {row.key: row.value for row in db.query(SystemSetting).all()}
            expected = list(_identity(settings, branch, "en"))
        finally:
            db.close()
        self.assertEqual(self.purchase_order_block(), expected,
                         "the order has to print the shared block, not one of its own")

    def test_the_block_carries_the_address_and_the_phone(self):
        rows = dict(self.purchase_order_block())
        self.assertEqual(rows.get("Address"), "12 El Geish St., Building 4, Ismailia, Ismailia", rows)
        self.assertEqual(rows.get("Phone"), "064 391 2288", rows)
        self.assertEqual(rows.get("Registration no. (RIN)"), "774552901", rows)


def _identity(settings, branch=None, lang="en"):
    """The identity block, with the ETA config resolved the way the documents resolve it.

    shared/pdf.py takes the config from its caller because shared/ may not import a module at all
    (tests/test_architecture_layout.py reads every import, local ones included), so a test that asks the block
    directly has to hand the config in too - otherwise it asks a different question than the paper does.
    """
    from app.modules.finance.einvoice_config import load_config_or_none
    return pharmacy_identity(settings, branch, lang, eta_cfg=load_config_or_none(settings, branch))
