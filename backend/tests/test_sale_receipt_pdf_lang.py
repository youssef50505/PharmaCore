"""The slip the customer keeps is printed in the language the shop works in (#1497).

It was English-only, dropped the customer on a credit sale, and was set in DejaVuSans, which carries no Arabic glyph
at all - so the font was the defect, not a missing translation. The route now takes `lang`, and an Arabic slip uses
the Arabic family, names the customer and says what the account stands at.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receiptlang_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.pdf import receipt_text  # noqa: E402

SETTINGS = {"pharmacy_name_en": "PharmaCore Care Pharmacy", "pharmacy_name_ar": "صيدلية فارما كير"}


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class SaleReceiptLanguageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                                  Medicine.controlled_class == "").first().id
            cust = Customer(name_en="Hassan El-Shazly", name_ar="حسن الشاذلي", phone="01000000005", debt_balance=95)
            db.add(cust)
            db.commit()
            cls.cust_id = cust.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        r = cls.c.post("/api/sales", headers=cls.admin, json={
            "branch_id": 1, "customer_id": cls.cust_id, "payment_method": "credit",
            "items": [{"medicine_id": cls.med_id, "quantity": 1}], "amount_paid": 0,
        })
        assert r.status_code == 200, r.text
        cls.sale_id = r.json()["id"]
        cls.total = r.json()["total_amount"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def text(self, lang):
        """The slip's words, built inside a session: the sale's payments and customer load lazily."""
        db = SessionLocal()
        try:
            return receipt_text(db.get(Sale, self.sale_id), SETTINGS, lang)
        finally:
            db.close()

    def test_the_arabic_slip_is_arabic_and_names_the_customer(self):
        text = self.text("ar")
        self.assertIn("إيصال بيع", text["title"])
        self.assertIn("صيدلية فارما كير", text["title"], "the shop's Arabic name, not the English one")
        self.assertEqual(text["headers"], ["الدواء", "التشغيلة", "الكمية", "السعر (ج.م)", "الإجمالي (ج.م)"])
        self.assertIn("آجل", text["subtitle"], "the rail the sale was paid on")
        joined = " | ".join(text["notes"])
        self.assertIn("حسن الشاذلي", joined, "a credit slip has to name who owes the money")
        self.assertIn("01000000005", joined)
        self.assertIn("على الحساب", joined)
        self.assertIn("الرصيد الحالي على العميل", joined)

    def test_the_english_slip_keeps_its_wording_and_names_the_customer_too(self):
        text = self.text("en")
        self.assertIn("Sales Receipt", text["title"])
        self.assertIn("Payment: CREDIT", text["subtitle"])
        joined = " | ".join(text["notes"])
        self.assertIn("Customer: Hassan El-Shazly", joined)
        self.assertIn("On account:", joined)
        self.assertIn("Balance on the customer now:", joined)

    def test_the_arabic_pdf_is_set_in_a_font_that_has_arabic_glyphs(self):
        r = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf?lang=ar", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertIn(b"Amiri", r.content, "the Arabic slip is not set in the Arabic family")

    def test_the_english_pdf_is_unchanged(self):
        r = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf", headers=self.admin)
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertNotIn(b"Amiri", r.content)

    def test_an_unknown_language_is_refused(self):
        r = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf?lang=fr", headers=self.admin)
        self.assertEqual(r.status_code, 422, r.text[:200])


if __name__ == "__main__":
    unittest.main()
