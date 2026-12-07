"""The paper that reaches the customer's hand: its language, and the pharmacy's identity on it.

Two defects on the same sheet (#1828): the Arabic receipt came back byte for byte identical to the English one, and a
branch whose e-invoice submission was switched off printed no registration number, no branch code and no till serial -
the customer was handed a receipt with no issuer on it. The identity of the seller is not an e-receipt artefact; the
UUID and the QR code are.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_identity_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import (  # noqa: E402
    pharmacy_identity, receipt_eta_notice, receipt_eta_notice_lines, receipt_identity_rows,
    sale_receipt_document,
)
from app.shared.services import get_settings_dict  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReceiptIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            for key, value in {
                "tax_number": "774552901", "eta_rin": "774552901", "eta_pos_serial": "POS-7",
                "eta_branch_code_1": "3", "eta_enabled": "0",
                "eta_branch_street_1": "12 El Geish St.", "eta_branch_building_1": "Building 4",
                "eta_branch_region_city_1": "Ismailia", "eta_branch_governorate_1": "Ismailia",
                "phone": "064 391 2288",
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
        assert cls.c.post("/api/shifts/open", headers=cls.h,
                          json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sale_id(self):
        db = SessionLocal()
        try:
            med_id = db.query(Medicine).first().id
        finally:
            db.close()
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def receipt(self, sale_id, lang):
        r = self.c.get(f"/api/sales/{sale_id}/receipt/pdf", headers=self.h, params={"lang": lang})
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertTrue(r.content.startswith(b"%PDF"), r.content[:8])
        return r.content

    def eta_for(self, sale_id, state="disabled", lang="en"):
        """The identity facts the paper is built from, taken from the real builder in the state a branch can be in."""
        from app.models import Sale
        from app.modules.finance.einvoice_service import receipt_eta
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "eta_enabled").first()
            row.value = "1" if state == "missing" else "0"
            db.commit()
            settings = get_settings_dict(db)
            sale = db.query(Sale).filter(Sale.id == sale_id).first()
            eta = receipt_eta(sale, settings, db=db, lang=lang)
            self.assertEqual(eta["state"], state, eta)
            row.value = "0"
            db.commit()
            return eta, settings
        finally:
            db.close()

    def test_the_arabic_receipt_is_not_the_english_one(self):
        """The one test that would have caught #1828 on day one."""
        sid = self.sale_id()
        ar, en = self.receipt(sid, "ar"), self.receipt(sid, "en")
        self.assertNotEqual(ar, en, "the Arabic receipt is byte for byte the English one (#1828)")

    def test_the_arabic_receipt_is_written_in_arabic(self):
        db = SessionLocal()
        try:
            from app.models import Sale
            sale = db.query(Sale).filter(Sale.id == self.sale_id()).first()
            settings = get_settings_dict(db)
            doc = sale_receipt_document(sale, settings, "ar")
        finally:
            db.close()
        arabic = [doc["title"]] + list(doc["headers"])
        for text in arabic:
            self.assertRegex(str(text), r"[\u0600-\u06FF]", f"the Arabic paper has a Latin label: {text!r}")

    def test_the_registration_number_prints_with_eta_switched_off(self):
        eta, _settings = self.eta_for(self.sale_id(), state="disabled")
        rows = dict(receipt_identity_rows(eta, "ar"))
        self.assertEqual(rows.get("رقم التسجيل الضريبي (RIN)"), "774552901", rows)
        self.assertEqual(rows.get("سيريال الكاشير"), "POS-7", rows)
        self.assertEqual(rows.get("كود الفرع"), "3", rows)

    def test_the_missing_credentials_paper_says_the_submission_is_stopped(self):
        eta, _settings = self.eta_for(self.sale_id(), state="missing")
        notice = receipt_eta_notice(eta)
        self.assertIn("متوقف", notice[1], notice)
        self.assertIn("ناقصة", notice[1], notice)
        rows = dict(receipt_identity_rows(eta, "ar"))
        self.assertEqual(rows.get("رقم التسجيل الضريبي (RIN)"), "774552901",
                         "the issuer is named whatever the submission state is")

    def test_the_receipt_and_the_statement_agree_on_who_issued_the_paper(self):
        """One identity, two papers: the shared facts have to match row for row, in the same order."""
        eta, settings = self.eta_for(self.sale_id(), lang="ar")
        db = SessionLocal()
        try:
            from app.models import Branch
            branch = db.get(Branch, 1)
        finally:
            db.close()
        receipt_rows = receipt_identity_rows(eta, "ar")
        statement_rows = _identity(settings, branch, "ar")
        shared = ["البائع", "العنوان", "رقم التسجيل الضريبي (RIN)"]
        receipt_shared = [row for row in receipt_rows if row[0] in shared]
        statement_shared = [row for row in statement_rows if row[0] in shared]
        self.assertEqual(receipt_shared, statement_shared,
                         f"the receipt and the statement disagree on the issuer:\n{receipt_shared}\n{statement_shared}")

    def test_the_arabic_receipt_names_the_payment_method_in_arabic(self):
        """The block printed the till's own word: an Arabic receipt said "Payment method: CASH" (#1828)."""
        eta, _ = self.eta_for(self.sale_id(), lang="ar")
        rows = dict(receipt_identity_rows(eta, "ar"))
        self.assertEqual(rows.get("طريقة الدفع"), "نقدي", rows)
        en_eta, _ = self.eta_for(self.sale_id(), lang="en")
        self.assertEqual(dict(receipt_identity_rows(en_eta, "en")).get("Payment method"), "CASH")

    def test_each_paper_takes_the_pharmacy_name_in_its_own_language(self):
        """The settings carry both names, so neither paper has to borrow the other language's (#1828)."""
        ar_eta, _ = self.eta_for(self.sale_id(), lang="ar")
        en_eta, _ = self.eta_for(self.sale_id(), lang="en")
        self.assertEqual(ar_eta["seller_name"], "صيدلية فارما كور للعناية الدوائية", ar_eta["seller_name"])
        self.assertEqual(en_eta["seller_name"], "PharmaCore Care Pharmacy", en_eta["seller_name"])

    def test_a_zero_branch_code_is_not_printed_on_the_receipt(self):
        """Zero is the column's default, not a code: the receipt follows the rule the statement and the PO follow."""
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "eta_branch_code_1").first()
            row.value = "0"
            db.commit()
        finally:
            db.close()
        try:
            eta, _ = self.eta_for(self.sale_id(), lang="ar")
            rows = dict(receipt_identity_rows(eta, "ar"))
            self.assertNotIn("كود الفرع", rows, rows)
            self.assertIn("رقم التسجيل الضريبي (RIN)", rows, "the issuer is still named")
        finally:
            db = SessionLocal()
            try:
                row = db.query(SystemSetting).filter(SystemSetting.key == "eta_branch_code_1").first()
                row.value = "3"
                db.commit()
            finally:
                db.close()

    def test_the_arabic_notice_opens_in_arabic(self):
        """An Arabic paper whose warning starts in English makes the customer read past a sentence he may not read."""
        eta, _ = self.eta_for(self.sale_id(), lang="ar")
        lines = receipt_eta_notice_lines(eta, "ar")
        self.assertGreaterEqual(len(lines), 2, lines)
        self.assertRegex(lines[0], r"[\u0600-\u06FF]", lines)
        self.assertEqual(receipt_eta_notice_lines(eta, "en")[0], receipt_eta_notice(eta)[0])


def _identity(settings, branch=None, lang="en"):
    """The identity block, with the ETA config resolved the way the documents resolve it.

    shared/pdf.py takes the config from its caller because shared/ may not import a module at all
    (tests/test_architecture_layout.py reads every import, local ones included), so a test that asks the block
    directly has to hand the config in too - otherwise it asks a different question than the paper does.
    """
    from app.modules.finance.einvoice_config import load_config_or_none
    return pharmacy_identity(settings, branch, lang, eta_cfg=load_config_or_none(settings, branch))
