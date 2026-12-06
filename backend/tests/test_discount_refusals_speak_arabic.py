"""The discount refusals speak Arabic at the counter, and say what the discount can be.

A discount refused with "Cashiers cannot apply combined discounts above 10%" leaves the cashier holding a customer
who wants to know why, and holding a number they cannot read: the till shows the server's detail verbatim. So each of
the three discount refusals now answers Arabic first, names the discount that was asked for and the one that is
allowed, and keeps the server's English sentence after it in brackets for an English client (#1537's shape).

The sentences are the counter's, not the audit log's: what the cashier can do next - lower the discount, or hand the
sale to a pharmacist or the owner. Isolated temporary SQLite database."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_discar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'discar.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")

LOGINS = {"cashier": ("cashier", "cash123"), "pharmacist": ("pharmacist", "pharma123"), "admin": ("admin", "admin123")}


class DiscountRefusalsSpeakArabic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.is_active.is_(True), Medicine.selling_price > 0).first()
            cls.med_id = med.id
            cls.price = float(med.selling_price)
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"], json={"opening_cash": 500})
        self.assertIn(r.status_code, (200, 400), r.text)  # 400 when the seed already left this drawer open

    def _sale(self, role, discount, quantity=10):
        return self.c.post("/api/sales", headers=self.h[role], json={
            "branch_id": self.branch_id,
            "items": [{"medicine_id": self.med_id, "quantity": quantity, "unit": "box"}],
            "payment_method": "cash", "amount_paid": self.price * quantity * 2, "discount_amount": discount,
        })

    def test_the_cashier_cap_says_the_discount_asked_for_and_the_one_allowed(self):
        gross = round(self.price * 10, 2)
        r = self._sale("cashier", round(gross * 0.15, 2))
        self.assertEqual(r.status_code, 403, r.text)
        body = r.json()
        self.assertEqual(body.get("code"), "discount_cap_cashier", body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn("15%", detail, f"the discount asked for is not in the sentence: {detail}")
        self.assertIn("10%", detail, f"the discount allowed is not in the sentence: {detail}")
        self.assertIn("pharmacist", detail, f"the English sentence is kept for an English client: {detail}")
        self.assertIn("owner", detail, f"the English sentence is kept for an English client: {detail}")

    def test_the_pharmacist_cap_says_the_discount_asked_for_and_the_one_allowed(self):
        gross = round(self.price * 10, 2)
        r = self._sale("pharmacist", round(gross * 0.25, 2))
        self.assertEqual(r.status_code, 403, r.text)
        body = r.json()
        self.assertEqual(body.get("code"), "discount_needs_admin", body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn("25%", detail, f"the discount asked for is not in the sentence: {detail}")
        self.assertIn("20%", detail, f"the discount allowed is not in the sentence: {detail}")
        self.assertIn("admin", detail, f"the English sentence is kept for an English client: {detail}")

    def test_a_discount_over_the_invoice_says_both_amounts(self):
        gross = round(self.price * 10, 2)
        r = self._sale("admin", round(gross + 50, 2))
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        self.assertEqual(body.get("code"), "discount_exceeds_total", body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn(f"{gross:.2f}", detail, f"the invoice value is not in the sentence: {detail}")
        self.assertIn(f"{gross + 50:.2f}", detail, f"the discount asked for is not in the sentence: {detail}")
        self.assertIn("Total discount cannot exceed the invoice value", detail,
                      f"the English sentence is kept for an English client: {detail}")


if __name__ == "__main__":
    unittest.main()
