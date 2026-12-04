"""A credit sale's receipt has to say what is still owed. It shows the total and what was paid, so a customer reading
"TOTAL 136.00, Paid 68.00" is left to work out the rest himself; the insurance path already names both shares."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_credit_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import _sale_receipt_rows  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReceiptCreditLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            cls.price = Decimal(str(db.get(Medicine, cls.med_id).selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows_for(self, sale_id):
        db = SessionLocal()
        try:
            return _sale_receipt_rows(db.get(Sale, sale_id))
        finally:
            db.close()

    def labels(self, rows):
        return [r[3] for r in rows]

    def test_a_credit_sale_receipt_names_what_is_still_owed(self):
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Credit Buyer", "phone": "01200120001", "address": "12 Nile Street"}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "credit",
            "amount_paid": float(self.price), "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        owed = Decimal(str(sale["total_amount"])) - Decimal(str(sale["amount_paid"]))
        self.assertGreater(owed, 0)
        rows = self.rows_for(sale["id"])
        line = next((row for row in rows if row[3] == "On account"), None)
        self.assertIsNotNone(line, f"the credit receipt does not say what is still owed: {self.labels(rows)}")
        self.assertEqual(Decimal(line[4]), owed)

    def test_a_paid_in_full_receipt_says_nothing_about_debt(self):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        labels = self.labels(self.rows_for(r.json()["id"]))
        self.assertNotIn("On account", labels)
        self.assertIn("Paid / Change", labels)
